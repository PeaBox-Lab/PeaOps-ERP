"""GST e-invoice (IRN) gateway client.

Talks to a NIC-compatible GST e-invoice gateway configured via
``PEAOPS_GST_API_BASE_URL`` (and optional ``PEAOPS_GST_API_TOKEN`` bearer).
The wire contract here is the gateway's JSON shape: registration returns
``irn``/``IRN``, ``ackNo``/``ack_no``, ``ackDt``/``ack_date`` and
``signedQrCode``/``signed_qr_code``; cancellation is acknowledged with the
same IRN. An unconfigured gateway fails closed with
:class:`GstNotConfiguredError` — registration never fakes success.
"""
import httpx

from app.core.config import settings


class GstNotConfiguredError(RuntimeError):
    pass


class GstApiError(RuntimeError):
    pass


def _headers() -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if settings.gst_api_token:
        headers["Authorization"] = f"Bearer {settings.gst_api_token}"
    return headers


def _base_url() -> str:
    base = (settings.gst_api_base_url or "").strip().rstrip("/")
    if not base:
        raise GstNotConfiguredError(
            "GST API is not configured; set PEAOPS_GST_API_BASE_URL on the API server")
    return base


def _post(path: str, payload: dict) -> dict:
    try:
        response = httpx.post(f"{_base_url()}{path}", json=payload, headers=_headers(), timeout=30.0)
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as exc:
        detail = ""
        try:
            body = exc.response.json()
            detail = str(body.get("message") or body.get("error") or "") if isinstance(body, dict) else ""
        except Exception:  # noqa: BLE001 - best-effort error extraction
            detail = ""
        raise GstApiError(f"GST gateway returned HTTP {exc.response.status_code}"
                          + (f": {detail}" if detail else "")) from exc
    except httpx.HTTPError as exc:
        raise GstApiError(f"GST gateway request failed: {exc}") from exc
    if not isinstance(data, dict):
        raise GstApiError("GST gateway response is not an object")
    return data


def register_irn(payload: dict) -> dict:
    """Register an e-invoice payload; returns normalised IRN details."""
    data = _post("/einvoice/irn", payload)
    irn = data.get("irn") or data.get("IRN") or ""
    if not irn:
        raise GstApiError("GST gateway response did not include an IRN")
    return {
        "irn": str(irn),
        "ack_no": str(data.get("ackNo") or data.get("ack_no") or ""),
        "ack_date": str(data.get("ackDt") or data.get("ack_date") or ""),
        "signed_qr_code": str(data.get("signedQrCode") or data.get("signed_qr_code") or ""),
    }


def cancel_irn(irn: str, reason_code: int, remark: str = "") -> dict:
    data = _post("/einvoice/irn/cancel", {"irn": irn, "reasonCode": int(reason_code), "remark": remark})
    return {"irn": str(data.get("irn") or data.get("IRN") or irn), "cancelled": True}


def generate_eway(payload: dict) -> dict:
    """Generate an e-way bill; returns normalised EWB number and validity."""
    data = _post("/einvoice/eway", payload)
    ewb_no = data.get("ewbNo") or data.get("ewb_no") or ""
    if not ewb_no:
        raise GstApiError("GST gateway response did not include an e-way bill number")
    return {
        "ewb_no": str(ewb_no),
        "valid_up_to": str(data.get("validUpto") or data.get("valid_up_to") or ""),
    }


def cancel_eway(ewb_no: str, reason_code: int, remark: str = "") -> dict:
    data = _post("/einvoice/eway/cancel", {"ewbNo": ewb_no, "reasonCode": int(reason_code), "remark": remark})
    return {"ewb_no": str(data.get("ewbNo") or data.get("ewb_no") or ewb_no), "cancelled": True}
