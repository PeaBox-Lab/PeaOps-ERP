"""GST compliance endpoints: IRN registration/cancellation and GSTR exports.

Registration persists an :class:`EInvoiceRecord` per invoice. The payload
is built by the same builder as the JSON download endpoint; the NIC call
goes through ``app.services.gst_client`` and fails closed (409, with the
failure persisted) when the gateway is not configured.
"""
import json
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.finance_routes import _audit
from app.api.routes import _build_einvoice_payload, _hsn_for_line, _state_code
from app.api.tenant import entity_for_company, require_company_access
from app.core.db import get_db
from app.core.timeutil import utcnow
from app.domain.models import Company, EInvoiceRecord, Invoice, Party
from app.services import gst_client
from app.security.service import require_permission

router = APIRouter(prefix="/api/v1/gst", tags=["gst-compliance"])

ZERO = Decimal("0.00")


class CancelIrnIn(BaseModel):
    reason_code: int = Field(ge=1, le=3)
    remark: str = Field(default="", max_length=500)


def _record_view(db: Session, record: EInvoiceRecord, invoice_number: str = "", replayed: bool = False) -> dict:
    return {
        "id": record.id, "company_id": record.company_id, "invoice_id": record.invoice_id,
        "invoice_number": invoice_number, "status": record.status, "irn": record.irn,
        "ack_no": record.ack_no, "ack_date": record.ack_date,
        "signed_qr_code": record.signed_qr_code, "error_message": record.error_message,
        "registered_at": record.registered_at, "cancelled_at": record.cancelled_at,
        "replayed": replayed,
    }


def _load_record(db: Session, company_id: int, invoice_id: int) -> EInvoiceRecord | None:
    return db.scalar(select(EInvoiceRecord).where(
        EInvoiceRecord.company_id == company_id, EInvoiceRecord.invoice_id == invoice_id))


def _tax_split(db: Session, inv: Invoice, company: Company | None) -> tuple[Decimal, Decimal, Decimal, Decimal, Party | None]:
    """(taxable, cgst, sgst, igst, buyer) using the seller/buyer state rule."""
    buyer = db.get(Party, inv.party_id)
    seller_state = (company.state_code if company else None) or _state_code(company.gstin if company else None)
    buyer_state = _state_code(buyer.gstin if buyer else None)
    intra = bool(seller_state and buyer_state and seller_state == buyer_state)
    tax = Decimal(inv.tax_amount or 0)
    if intra:
        half = (tax / 2).quantize(Decimal("0.01"))
        return Decimal(inv.subtotal or 0), half, half, ZERO, buyer
    return Decimal(inv.subtotal or 0), ZERO, ZERO, tax, buyer


def _money(value: Decimal) -> str:
    return str(Decimal(value).quantize(Decimal("0.01")))


@router.post("/invoices/{invoice_id}/register")
def register_einvoice(invoice_id: int, db: Session = Depends(get_db),
                      principal=Depends(require_permission("finance:invoice"))):
    inv = db.scalar(select(Invoice).options(selectinload(Invoice.lines)).where(Invoice.id == invoice_id))
    if not inv:
        raise HTTPException(404, "Invoice not found")
    require_company_access(principal, inv.company_id)
    if inv.invoice_type != "ar":
        raise HTTPException(400, "E-invoice IRN registration applies to AR (sales) invoices only")
    if inv.status not in {"open", "partially_paid", "paid"}:
        raise HTTPException(409, "Only posted sales invoices can be registered for IRN")

    record = _load_record(db, inv.company_id, inv.id)
    if record and record.status == "registered":
        return _record_view(db, record, inv.number, replayed=True)
    if not record:
        record = EInvoiceRecord(company_id=inv.company_id, invoice_id=inv.id, status="draft")
        db.add(record); db.flush()

    payload = _build_einvoice_payload(db, inv)
    record.payload_json = json.dumps(payload, sort_keys=True, default=str)
    try:
        result = gst_client.register_irn(payload)
    except gst_client.GstNotConfiguredError as exc:
        record.status = "failed"; record.error_message = str(exc)
        db.commit()
        raise HTTPException(409, str(exc)) from exc
    except gst_client.GstApiError as exc:
        record.status = "failed"; record.error_message = str(exc)
        db.commit()
        raise HTTPException(502, str(exc)) from exc

    record.status = "registered"
    record.irn = result["irn"]; record.ack_no = result["ack_no"]; record.ack_date = result["ack_date"]
    record.signed_qr_code = result["signed_qr_code"]; record.error_message = ""
    record.registered_at = utcnow(); record.cancelled_at = None
    _audit(db, "register_irn", "e_invoice_record", record.id, record.irn,
           actor=str(principal["sub"]), company_id=inv.company_id)
    db.commit(); db.refresh(record)
    return _record_view(db, record, inv.number)


@router.get("/invoices/{invoice_id}")
def get_einvoice(invoice_id: int, db: Session = Depends(get_db),
                 principal=Depends(require_permission("data:view"))):
    inv = entity_for_company(db, Invoice, invoice_id, principal, "Invoice")
    record = _load_record(db, inv.company_id, inv.id)
    if not record:
        raise HTTPException(404, "No e-invoice record for this invoice")
    return _record_view(db, record, inv.number)


@router.post("/invoices/{invoice_id}/cancel")
def cancel_einvoice(invoice_id: int, data: CancelIrnIn, db: Session = Depends(get_db),
                    principal=Depends(require_permission("finance:invoice"))):
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id))
    if not inv:
        raise HTTPException(404, "Invoice not found")
    require_company_access(principal, inv.company_id)
    record = _load_record(db, inv.company_id, inv.id)
    if not record or record.status != "registered":
        raise HTTPException(409, "Only a registered e-invoice can be cancelled")
    try:
        gst_client.cancel_irn(record.irn or "", data.reason_code, data.remark)
    except gst_client.GstNotConfiguredError as exc:
        raise HTTPException(409, str(exc)) from exc
    except gst_client.GstApiError as exc:
        raise HTTPException(502, str(exc)) from exc
    record.status = "cancelled"; record.cancelled_at = utcnow()
    _audit(db, "cancel_irn", "e_invoice_record", record.id, record.irn or "",
           actor=str(principal["sub"]), company_id=inv.company_id)
    db.commit(); db.refresh(record)
    return _record_view(db, record, inv.number)


def _outward_invoices(db: Session, company_id: int, from_date: date, to_date: date) -> list[Invoice]:
    if to_date < from_date:
        raise HTTPException(400, "to_date cannot precede from_date")
    return db.scalars(select(Invoice).options(selectinload(Invoice.lines)).where(
        Invoice.company_id == company_id, Invoice.invoice_type == "ar",
        Invoice.status.in_(["open", "partially_paid", "paid"]),
        Invoice.invoice_date >= from_date, Invoice.invoice_date <= to_date,
    ).order_by(Invoice.invoice_date, Invoice.id)).all()


@router.get("/gstr1")
def gstr1_export(company_id: int = Query(...), from_date: date = Query(...), to_date: date = Query(...),
                 db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    company = db.get(Company, company_id)
    b2b, b2cl = [], []
    hsn_totals: dict[str, list[Decimal]] = {}
    total_taxable = total_tax = ZERO
    for inv in _outward_invoices(db, company_id, from_date, to_date):
        taxable, cgst, sgst, igst, buyer = _tax_split(db, inv, company)
        entry = {
            "inv_no": inv.number, "inv_date": inv.invoice_date.isoformat(),
            "buyer_name": buyer.name if buyer else "",
            "taxable_value": _money(taxable), "cgst": _money(cgst), "sgst": _money(sgst),
            "igst": _money(igst), "total": _money(Decimal(inv.total_amount or 0)),
            "irn": None,
        }
        record = _load_record(db, company_id, inv.id)
        if record and record.status == "registered":
            entry["irn"] = record.irn
        if buyer is not None and buyer.gstin:
            entry["buyer_gstin"] = buyer.gstin
            b2b.append(entry)
        else:
            b2cl.append(entry)
        total_taxable += taxable
        total_tax += cgst + sgst + igst
        for line in inv.lines:
            hsn = _hsn_for_line(db, company_id, line)
            bucket = hsn_totals.setdefault(hsn, [ZERO, ZERO])
            bucket[0] += Decimal(line.net_amount)
            bucket[1] += Decimal(line.tax_amount)
    return {
        "gstin": company.gstin if company else None,
        "from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
        "b2b": b2b, "b2cl": b2cl,
        "hsn": [{"hsn": code, "taxable_value": _money(vals[0]), "tax": _money(vals[1])}
                for code, vals in sorted(hsn_totals.items())],
        "totals": {"invoice_count": len(b2b) + len(b2cl),
                   "taxable_value": _money(total_taxable), "tax": _money(total_tax)},
    }


@router.get("/gstr3b")
def gstr3b_export(company_id: int = Query(...), from_date: date = Query(...), to_date: date = Query(...),
                  db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    company = db.get(Company, company_id)
    taxable_total = cgst_total = sgst_total = igst_total = ZERO
    invoices = _outward_invoices(db, company_id, from_date, to_date)
    for inv in invoices:
        taxable, cgst, sgst, igst, _buyer = _tax_split(db, inv, company)
        taxable_total += taxable; cgst_total += cgst; sgst_total += sgst; igst_total += igst
    return {
        "gstin": company.gstin if company else None,
        "from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
        "taxable_value": _money(taxable_total), "cgst": _money(cgst_total),
        "sgst": _money(sgst_total), "igst": _money(igst_total),
        "total_tax": _money(cgst_total + sgst_total + igst_total),
        "invoice_count": len(invoices),
    }
