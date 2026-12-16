
import json

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from app.core.db import SessionLocal

from .policy import permission_for
from .rules import authorize
from .service import is_wildcard, principal_from_token


async def authorization_policy(request: Request, call_next):
    # Identify required permission
    required = permission_for(request.method, request.url.path)
    if not required:
        return await call_next(request)
    header = request.headers.get('authorization', '')
    if not header.startswith('Bearer '):
        return JSONResponse(status_code=401, content={'detail': 'Authentication required'})
    try:
        with SessionLocal() as db:
            principal = principal_from_token(db, header[7:])
        authorize(set(principal.get('permissions', [])), required)
    except PermissionError as exc:
        return JSONResponse(status_code=403, content={'detail': str(exc)})
    except (HTTPException, ValueError) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        return JSONResponse(status_code=401, content={'detail': detail})

    # Enforce company isolation for non-platform users. Only super_admin:*
    # (platform) principals may cross tenants; a company admin holding
    # 'admin:*' stays tenant-bound, matching require_company_access below
    # service.is_wildcard. switch-company is exempt because it targets a
    # *different* company by design and performs its own authoritative
    # accessible-company check in the endpoint.
    if not is_wildcard(principal) and request.url.path != '/api/v1/auth/switch-company':
        token_company = str(principal.get('company_id', ''))
        # query params
        q_company = request.query_params.getlist('company_id')
        if q_company and any(str(v) != token_company for v in q_company):
            return JSONResponse(status_code=403, content={'detail': 'Cross-company access denied'})
        # JSON body
        try:
            body_bytes = await request.body()
            if body_bytes:
                body = json.loads(body_bytes)
                if isinstance(body, dict):
                    body_cid = body.get('company_id')
                    if body_cid is not None and str(body_cid) != token_company:
                        return JSONResponse(status_code=403, content={'detail': 'Cross-company access denied'})
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Non-JSON body (form, multipart, empty): no company_id to cross-check.
            body = None

    request.state.principal = principal
    return await call_next(request)
