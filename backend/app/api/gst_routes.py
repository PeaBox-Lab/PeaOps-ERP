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
from app.domain.models import (
    Company,
    EInvoiceRecord,
    EWayBillRecord,
    Invoice,
    Item,
    Party,
    Payment,
    SalesDelivery,
    SalesOrder,
    TdsRate,
)
from app.security.service import require_permission
from app.services import gst_client

router = APIRouter(prefix="/api/v1/gst", tags=["gst-compliance"])

ZERO = Decimal("0.00")


class CancelIrnIn(BaseModel):
    reason_code: int = Field(ge=1, le=3)
    remark: str = Field(default="", max_length=500)


class EwayGenerateIn(BaseModel):
    distance_km: int = Field(gt=0)
    vehicle_no: str = Field(min_length=1, max_length=20)
    transporter_id: str = Field(default="", max_length=15)
    transporter_name: str = Field(default="", max_length=100)
    from_pin: str = Field(default="", max_length=6)
    to_pin: str = Field(default="", max_length=6)


class EwayCancelIn(BaseModel):
    reason_code: int = Field(ge=1, le=4)
    remark: str = Field(default="", max_length=500)


class TdsRateCreate(BaseModel):
    company_id: int
    section: str = Field(min_length=1, max_length=20)
    rate_pct: Decimal = Field(ge=0, le=100)
    threshold_amount: Decimal = Field(default=Decimal("0"), ge=0)
    nature_of_payment: str = Field(default="", max_length=500)
    active: bool = True


def _record_view(_db: Session, record: EInvoiceRecord, invoice_number: str = "", replayed: bool = False) -> dict:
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


def _inward_invoices(db: Session, company_id: int, from_date: date, to_date: date) -> list[Invoice]:
    if to_date < from_date:
        raise HTTPException(400, "to_date cannot precede from_date")
    return db.scalars(select(Invoice).where(
        Invoice.company_id == company_id, Invoice.invoice_type == "ap",
        Invoice.status.in_(["open", "partially_paid", "paid"]),
        Invoice.invoice_date >= from_date, Invoice.invoice_date <= to_date,
    ).order_by(Invoice.invoice_date, Invoice.id)).all()


def _inward_tax_split(db: Session, inv: Invoice, company: Company | None) -> tuple[Decimal, Decimal, Decimal, Decimal, Party | None]:
    """(taxable, cgst, sgst, igst, supplier) — mirror of _tax_split with the
    supplier/buyer roles reversed: intra-state when the supplier's GSTIN
    state matches the company's state, otherwise IGST."""
    supplier = db.get(Party, inv.party_id)
    company_state = (company.state_code if company else None) or _state_code(company.gstin if company else None)
    supplier_state = _state_code(supplier.gstin if supplier else None)
    intra = bool(company_state and supplier_state and company_state == supplier_state)
    tax = Decimal(inv.tax_amount or 0)
    if intra:
        half = (tax / 2).quantize(Decimal("0.01"))
        return Decimal(inv.subtotal or 0), half, half, ZERO, supplier
    return Decimal(inv.subtotal or 0), ZERO, ZERO, tax, supplier


def _inward_totals(db: Session, company_id: int, company: Company | None,
                   from_date: date, to_date: date) -> dict:
    taxable_total = cgst_total = sgst_total = igst_total = ZERO
    invoices = _inward_invoices(db, company_id, from_date, to_date)
    for inv in invoices:
        taxable, cgst, sgst, igst, _supplier = _inward_tax_split(db, inv, company)
        taxable_total += taxable; cgst_total += cgst; sgst_total += sgst; igst_total += igst
    return {"taxable": taxable_total, "cgst": cgst_total, "sgst": sgst_total,
            "igst": igst_total, "count": len(invoices)}


@router.get("/inward")
def gst_inward_register(company_id: int = Query(...), from_date: date = Query(...), to_date: date = Query(...),
                        db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    """Inward supplies register (GSTR-2A-style, derived from posted AP invoices).

    ITC heads split by supplier-vs-company state; cess is not modelled on
    invoice lines and is reported as 0.00. Portal GSTR-2B matching is not
    performed — this register is the books-side view ITC is claimed from.
    """
    require_company_access(principal, company_id)
    company = db.get(Company, company_id)
    entries = []
    taxable_total = cgst_total = sgst_total = igst_total = ZERO
    for inv in _inward_invoices(db, company_id, from_date, to_date):
        taxable, cgst, sgst, igst, supplier = _inward_tax_split(db, inv, company)
        entries.append({
            "inv_no": inv.number, "inv_date": inv.invoice_date.isoformat(),
            "supplier_name": supplier.name if supplier else "",
            "supplier_gstin": supplier.gstin if supplier and supplier.gstin else "",
            "taxable_value": _money(taxable), "cgst": _money(cgst), "sgst": _money(sgst),
            "igst": _money(igst), "cess": _money(ZERO), "total": _money(Decimal(inv.total_amount or 0)),
            "status": inv.status,
        })
        taxable_total += taxable; cgst_total += cgst; sgst_total += sgst; igst_total += igst
    return {
        "gstin": company.gstin if company else None,
        "from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
        "invoices": entries,
        "totals": {"invoice_count": len(entries), "taxable_value": _money(taxable_total),
                   "cgst": _money(cgst_total), "sgst": _money(sgst_total),
                   "igst": _money(igst_total), "cess": _money(ZERO),
                   "tax": _money(cgst_total + sgst_total + igst_total)},
    }


@router.get("/itc-summary")
def gst_itc_summary(company_id: int = Query(...), from_date: date = Query(...), to_date: date = Query(...),
                    db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    """ITC available (inward) vs outward tax liability for the period.

    Net payable is reported at whole-tax level: head-wise set-off ordering
    (IGST-first utilisation rules) is not modelled, so compare the totals
    and the per-head indicative rows rather than filing head-wise amounts
    directly from this summary.
    """
    require_company_access(principal, company_id)
    company = db.get(Company, company_id)
    inward = _inward_totals(db, company_id, company, from_date, to_date)
    out_taxable = out_cgst = out_sgst = out_igst = ZERO
    outward = _outward_invoices(db, company_id, from_date, to_date)
    for inv in outward:
        taxable, cgst, sgst, igst, _buyer = _tax_split(db, inv, company)
        out_taxable += taxable; out_cgst += cgst; out_sgst += sgst; out_igst += igst
    itc_total = inward["cgst"] + inward["sgst"] + inward["igst"]
    out_total = out_cgst + out_sgst + out_igst
    rows = [
        {"head": "IGST", "itc": _money(inward["igst"]), "outward_tax": _money(out_igst),
         "net_indicative": _money(out_igst - inward["igst"])},
        {"head": "CGST", "itc": _money(inward["cgst"]), "outward_tax": _money(out_cgst),
         "net_indicative": _money(out_cgst - inward["cgst"])},
        {"head": "SGST", "itc": _money(inward["sgst"]), "outward_tax": _money(out_sgst),
         "net_indicative": _money(out_sgst - inward["sgst"])},
        {"head": "CESS", "itc": _money(ZERO), "outward_tax": _money(ZERO), "net_indicative": _money(ZERO)},
        {"head": "Total", "itc": _money(itc_total), "outward_tax": _money(out_total),
         "net_indicative": _money(out_total - itc_total)},
    ]
    return {
        "gstin": company.gstin if company else None,
        "from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
        "inward_invoice_count": inward["count"], "outward_invoice_count": len(outward),
        "itc": {"taxable_value": _money(inward["taxable"]), "cgst": _money(inward["cgst"]),
                "sgst": _money(inward["sgst"]), "igst": _money(inward["igst"]),
                "cess": _money(ZERO), "total": _money(itc_total)},
        "outward": {"taxable_value": _money(out_taxable), "cgst": _money(out_cgst),
                    "sgst": _money(out_sgst), "igst": _money(out_igst),
                    "cess": _money(ZERO), "total": _money(out_total)},
        "net_payable_total": _money(max(out_total - itc_total, ZERO)),
        "credit_carried_forward": _money(max(itc_total - out_total, ZERO)),
        "rows": rows,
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
    inward = _inward_totals(db, company_id, company, from_date, to_date)
    itc_total = inward["cgst"] + inward["sgst"] + inward["igst"]
    out_total = cgst_total + sgst_total + igst_total
    return {
        "gstin": company.gstin if company else None,
        "from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
        "taxable_value": _money(taxable_total), "cgst": _money(cgst_total),
        "sgst": _money(sgst_total), "igst": _money(igst_total),
        "total_tax": _money(out_total),
        "invoice_count": len(invoices),
        "itc": {"cgst": _money(inward["cgst"]), "sgst": _money(inward["sgst"]),
                "igst": _money(inward["igst"]), "cess": _money(ZERO),
                "total": _money(itc_total), "inward_invoice_count": inward["count"]},
        "net_payable": _money(max(out_total - itc_total, ZERO)),
        "credit_carried_forward": _money(max(itc_total - out_total, ZERO)),
    }


# ---------------------------------------------------------------------------
# E-way bills
# ---------------------------------------------------------------------------
def _eway_view(record: EWayBillRecord, delivery_number: str = "", replayed: bool = False) -> dict:
    return {
        "id": record.id, "company_id": record.company_id, "delivery_id": record.delivery_id,
        "delivery_number": delivery_number, "status": record.status, "ewb_no": record.ewb_no,
        "valid_up_to": record.valid_up_to, "error_message": record.error_message,
        "generated_at": record.generated_at, "cancelled_at": record.cancelled_at,
        "replayed": replayed,
    }


@router.post("/sales-deliveries/{delivery_id}/ewaybill")
def generate_ewaybill(delivery_id: int, data: EwayGenerateIn, db: Session = Depends(get_db),
                      principal=Depends(require_permission("finance:invoice"))):
    delivery = entity_for_company(db, SalesDelivery, delivery_id, principal, "Sales delivery")
    if delivery.status != "posted":
        raise HTTPException(409, "Only posted sales deliveries can generate an e-way bill")
    record = db.scalar(select(EWayBillRecord).where(
        EWayBillRecord.company_id == delivery.company_id, EWayBillRecord.delivery_id == delivery.id))
    if record and record.status == "generated":
        return _eway_view(record, delivery.number, replayed=True)
    if not record:
        record = EWayBillRecord(company_id=delivery.company_id, delivery_id=delivery.id, status="draft")
        db.add(record); db.flush()

    company = db.get(Company, delivery.company_id)
    order = db.get(SalesOrder, delivery.sales_order_id) if delivery.sales_order_id else None
    buyer = db.get(Party, order.customer_id) if order else None
    items = []
    total_value = ZERO
    for idx, line in enumerate(delivery.lines):
        item = db.get(Item, line.item_id)
        value = Decimal(line.quantity) * Decimal(line.unit_cost)
        total_value += value
        items.append({"SlNo": idx + 1, "HsnCd": (item.hsn_code if item and item.hsn_code else "00000000"),
                      "ItemNm": item.name if item else f"Item {line.item_id}",
                      "Qty": float(line.quantity), "TaxableAmt": float(value)})
    payload = {
        "supplyType": "O", "subSupplyType": "1", "docType": "DLV", "docNo": delivery.number,
        "docDate": delivery.delivery_date.strftime("%d/%m/%Y"),
        "fromGstin": (company.gstin if company else "") or "",
        "toGstin": (buyer.gstin if buyer else "") or "",
        "fromPinCode": data.from_pin, "toPinCode": data.to_pin,
        "distanceKm": data.distance_km, "vehicleNo": data.vehicle_no,
        "transporterId": data.transporter_id, "transporterName": data.transporter_name,
        "totalValue": float(total_value), "itemList": items,
    }
    record.payload_json = json.dumps(payload, sort_keys=True, default=str)
    try:
        result = gst_client.generate_eway(payload)
    except gst_client.GstNotConfiguredError as exc:
        record.status = "failed"; record.error_message = str(exc)
        db.commit()
        raise HTTPException(409, str(exc)) from exc
    except gst_client.GstApiError as exc:
        record.status = "failed"; record.error_message = str(exc)
        db.commit()
        raise HTTPException(502, str(exc)) from exc
    record.status = "generated"; record.ewb_no = result["ewb_no"]
    record.valid_up_to = result["valid_up_to"]; record.error_message = ""
    record.generated_at = utcnow(); record.cancelled_at = None
    _audit(db, "generate_eway", "eway_bill_record", record.id, record.ewb_no or "",
           actor=str(principal["sub"]), company_id=delivery.company_id)
    db.commit(); db.refresh(record)
    return _eway_view(record, delivery.number)


@router.get("/sales-deliveries/{delivery_id}/ewaybill")
def get_ewaybill(delivery_id: int, db: Session = Depends(get_db),
                 principal=Depends(require_permission("data:view"))):
    delivery = entity_for_company(db, SalesDelivery, delivery_id, principal, "Sales delivery")
    record = db.scalar(select(EWayBillRecord).where(
        EWayBillRecord.company_id == delivery.company_id, EWayBillRecord.delivery_id == delivery.id))
    if not record:
        raise HTTPException(404, "No e-way bill record for this delivery")
    return _eway_view(record, delivery.number)


@router.post("/sales-deliveries/{delivery_id}/ewaybill/cancel")
def cancel_ewaybill(delivery_id: int, data: EwayCancelIn, db: Session = Depends(get_db),
                    principal=Depends(require_permission("finance:invoice"))):
    delivery = entity_for_company(db, SalesDelivery, delivery_id, principal, "Sales delivery")
    record = db.scalar(select(EWayBillRecord).where(
        EWayBillRecord.company_id == delivery.company_id, EWayBillRecord.delivery_id == delivery.id))
    if not record or record.status != "generated":
        raise HTTPException(409, "Only a generated e-way bill can be cancelled")
    try:
        gst_client.cancel_eway(record.ewb_no or "", data.reason_code, data.remark)
    except gst_client.GstNotConfiguredError as exc:
        raise HTTPException(409, str(exc)) from exc
    except gst_client.GstApiError as exc:
        raise HTTPException(502, str(exc)) from exc
    record.status = "cancelled"; record.cancelled_at = utcnow()
    _audit(db, "cancel_eway", "eway_bill_record", record.id, record.ewb_no or "",
           actor=str(principal["sub"]), company_id=delivery.company_id)
    db.commit(); db.refresh(record)
    return _eway_view(record, delivery.number)


# ---------------------------------------------------------------------------
# TDS/TCS configuration and summary
# ---------------------------------------------------------------------------
@router.get("/tds-rates")
def list_tds_rates(company_id: int = Query(...), db: Session = Depends(get_db),
                   principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(TdsRate).where(TdsRate.company_id == company_id).order_by(TdsRate.section)).all()
    return [{"id": r.id, "section": r.section, "rate_pct": str(r.rate_pct),
             "threshold_amount": str(r.threshold_amount), "nature_of_payment": r.nature_of_payment,
             "active": r.active} for r in rows]


@router.post("/tds-rates")
def create_tds_rate(data: TdsRateCreate, db: Session = Depends(get_db),
                    principal=Depends(require_permission("finance:configure"))):
    require_company_access(principal, data.company_id)
    section = data.section.strip().upper()
    existing = db.scalar(select(TdsRate).where(
        TdsRate.company_id == data.company_id, TdsRate.section == section))
    if existing:
        raise HTTPException(409, f"TDS/TCS section {section} is already configured")
    rate = TdsRate(company_id=data.company_id, section=section, rate_pct=data.rate_pct,
                   threshold_amount=data.threshold_amount, nature_of_payment=data.nature_of_payment,
                   active=data.active)
    db.add(rate); db.flush()
    _audit(db, "create", "tds_rate", rate.id, section, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(rate)
    return {"id": rate.id, "section": rate.section, "rate_pct": str(rate.rate_pct),
            "threshold_amount": str(rate.threshold_amount),
            "nature_of_payment": rate.nature_of_payment, "active": rate.active}


@router.get("/tds-summary")
def tds_summary(company_id: int = Query(...), from_date: date = Query(...), to_date: date = Query(...),
                db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    """26AS-style rollup: withheld totals per section/kind with challan coverage."""
    require_company_access(principal, company_id)
    if to_date < from_date:
        raise HTTPException(400, "to_date cannot precede from_date")
    payments = db.scalars(select(Payment).where(
        Payment.company_id == company_id, Payment.tds_amount > 0,
        Payment.payment_date >= from_date, Payment.payment_date <= to_date,
    ).order_by(Payment.payment_date)).all()
    grouped: dict[tuple[str, str], dict] = {}
    for payment in payments:
        kind = "TDS" if payment.payment_type == "payment" else "TCS"
        key = (payment.tds_section or "", kind)
        bucket = grouped.setdefault(key, {"payment_count": 0, "gross_amount": ZERO,
                                          "tax_withheld": ZERO, "with_challan": 0})
        bucket["payment_count"] += 1
        bucket["gross_amount"] += Decimal(payment.base_amount)
        bucket["tax_withheld"] += Decimal(payment.tds_amount)
        if payment.challan_ref:
            bucket["with_challan"] += 1
    return [{"section": section, "kind": kind, "payment_count": vals["payment_count"],
             "gross_amount": _money(vals["gross_amount"]), "tax_withheld": _money(vals["tax_withheld"]),
             "with_challan": vals["with_challan"]}
            for (section, kind), vals in sorted(grouped.items())]
