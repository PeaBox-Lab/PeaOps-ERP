
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from app.api.finance_routes import router as finance_router
from app.api.gst_routes import router as gst_router
from app.api.hr_routes import router as hr_router
from app.api.peawork_routes import router as peawork_router
from app.api.routes import router
from app.api.service_routes import router as service_router
from app.core.config import settings
from app.core.db import Base, engine
from app.core.middleware import security_headers
from app.core.rate_limit import rate_limit
from app.core.runtime import validate_runtime
from app.security.middleware import authorization_policy

runtime_errors = validate_runtime(settings.environment, settings.database_url, settings.secret_key, settings.allowed_origins)
if runtime_errors:
    raise RuntimeError("; ".join(runtime_errors))
if settings.auto_create_schema:
    Base.metadata.create_all(bind=engine)
_production_like = settings.environment.lower() in {"production", "staging"}
app = FastAPI(title="PeaOps ERP API", version="0.8.2",
              docs_url=None if _production_like else "/docs",
              redoc_url=None if _production_like else "/redoc",
              openapi_url=None if _production_like else "/openapi.json")

@app.on_event("startup")
def startup_self_check():
    try:
        from sqlalchemy import text

        from app.core.db import SessionLocal
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        logging.getLogger("peaops.startup").info("Startup self-check: database OK")
    except Exception as exc:
        raise RuntimeError(f"Startup self-check failed: {exc}") from exc
    if settings.report_scheduler_enabled:
        from app.services.report_scheduler import start_report_scheduler
        start_report_scheduler()
        logging.getLogger("peaops.startup").info("Report scheduler started")
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in settings.allowed_origins.split(",") if x.strip()], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.middleware("http")(security_headers)
app.middleware("http")(rate_limit)
app.middleware("http")(authorization_policy)
app.include_router(router)
app.include_router(hr_router)
app.include_router(finance_router)
app.include_router(peawork_router)
app.include_router(service_router)
app.include_router(gst_router)
_metrics = {"requests": 0, "errors": 0}

@app.middleware("http")
async def count_requests(request, call_next):
    _metrics["requests"] += 1
    response = await call_next(request)
    if response.status_code >= 500:
        _metrics["errors"] += 1
    return response

@app.get("/metrics")
def metrics():
    return _metrics

@app.get("/metrics/prometheus", response_class=PlainTextResponse)
def metrics_prometheus():
    return (
        "# HELP peaops_requests_total Total HTTP requests served.\n"
        "# TYPE peaops_requests_total counter\n"
        f"peaops_requests_total {_metrics['requests']}\n"
        "# HELP peaops_errors_total Total HTTP 5xx responses.\n"
        "# TYPE peaops_errors_total counter\n"
        f"peaops_errors_total {_metrics['errors']}\n"
        "# HELP peaops_build_info PeaOps build information.\n"
        "# TYPE peaops_build_info gauge\n"
        'peaops_build_info{version="0.8.2"} 1\n'
    )

@app.get("/")
def root():
    return {"product": "PeaOps", "version": "0.8.2", "message": "Pilot hardening operating core", "docs": "/docs"}
