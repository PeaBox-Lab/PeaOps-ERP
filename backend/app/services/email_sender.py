"""Generic document email sender using SMTP (env or saved smtp_settings table)."""
import smtplib
import ssl
from email.encoders import encode_base64
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText


def resolve_smtp(db):
    """Returns (host, port, username, password, from_address, use_tls) or (None,) if not configured."""
    from app.core.config import settings
    env = settings.smtp_host
    if env:
        return (env, settings.smtp_port, settings.smtp_username, settings.smtp_password, settings.smtp_from or settings.smtp_username, settings.smtp_tls)
    from sqlalchemy import select

    from app.domain.models import SmtpSetting
    from app.security.secretbox import decrypt_secret
    obj = db.scalar(select(SmtpSetting))
    if obj and obj.host and obj.active:
        return (obj.host, obj.port, obj.username, decrypt_secret(obj.password), obj.from_address or obj.username, obj.use_tls)
    return (None,)

def build_multipart(company_name, _doc_number, _document_type, to_email, subject, body_text, pdf_bytes, filename):
    msg = MIMEMultipart()
    msg['From'] = f"{company_name} <noreply@peaops.local>"
    msg['To'] = to_email
    msg['Subject'] = subject
    msg.attach(MIMEText(body_text, 'plain'))
    part = MIMEBase('application', 'octet-stream')
    part.set_payload(pdf_bytes)
    encode_base64(part)
    part.add_header('Content-Disposition', f'attachment; filename="{filename}"')
    msg.attach(part)
    return msg

def send_text_email(db, to_email, subject, body_text, attachment_bytes=None, filename=""):
    """Send a plain-text email with an optional attachment (scheduled reports).

    Returns the same shape as :func:`send_email`: ``{"sent": True, ...}`` on
    success, or ``{"sent": False, "reason": "smtp_not_configured", ...}``
    when no SMTP is configured. Raises RuntimeError on transport failure.
    """
    resolved = resolve_smtp(db)
    if not resolved or resolved[0] is None:
        link = f"mailto:{to_email}?subject={subject}&body={body_text}"
        return {"sent": False, "reason": "smtp_not_configured", "mailto": link, "to": to_email, "subject": subject}
    host, port, username, password, from_addr, use_tls = resolved
    msg = MIMEMultipart()
    msg['From'] = from_addr or "peaops@localhost"
    msg['To'] = to_email
    msg['Subject'] = subject
    msg.attach(MIMEText(body_text, 'plain'))
    if attachment_bytes:
        part = MIMEBase('application', 'octet-stream')
        part.set_payload(attachment_bytes)
        encode_base64(part)
        part.add_header('Content-Disposition', f'attachment; filename="{filename or "attachment.bin"}"')
        msg.attach(part)
    try:
        context = ssl.create_default_context() if use_tls else None
        with smtplib.SMTP(host, port, context=context) as server:
            if username:
                server.login(username, password)
            server.sendmail(msg['From'], [to_email], msg.as_string())
    except Exception as exc:
        raise RuntimeError(f"SMTP send failed: {exc}") from exc
    return {"sent": True, "to": to_email, "subject": subject}


def send_email(db, _company_name, _doc_number, _document_type, to_email, subject, body_text, pdf_bytes, filename):
    host, port, username, password, from_addr, use_tls = resolve_smtp(db)
    if host is None:
        link = f"mailto:{to_email}?subject={subject}&body={body_text}"
        return {"sent": False, "reason": "smtp_not_configured", "mailto": link, "to": to_email, "subject": subject}
    msg = MIMEMultipart()
    msg['From'] = from_addr or "peaops@localhost"
    msg['To'] = to_email
    msg['Subject'] = subject
    msg.attach(MIMEText(body_text, 'plain'))
    part = MIMEBase('application', 'octet-stream')
    part.set_payload(pdf_bytes)
    encode_base64(part)
    part.add_header('Content-Disposition', f'attachment; filename="{filename}"')
    msg.attach(part)
    try:
        context = ssl.create_default_context() if use_tls else None
        with smtplib.SMTP(host, port, context=context) as server:
            if username:
                server.login(username, password)
            server.sendmail(msg['From'], [to_email], msg.as_string())
    except Exception as exc:
        raise RuntimeError(f"SMTP send failed: {exc}") from exc
    return {"sent": True, "to": to_email, "subject": subject}