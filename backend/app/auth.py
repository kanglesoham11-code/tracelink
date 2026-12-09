"""JWT authentication with per-tenant claims.

Demo-grade by design and stated as such: signed HS256 tokens, one fixed analyst
per trading partner, no password database. The security property that matters
for Sentinel is not the login form — it is that ``tenant_id`` comes from the
verified token and is never accepted from a request body, query string or model
output.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Depends, Header, HTTPException, status

from .agents import _tenant_context
from .db import one
from .tools import TenantContext

SECRET = os.environ.get("SENTINEL_JWT_SECRET", "sentinel-development-secret-not-for-production")
ALGORITHM = "HS256"
TOKEN_TTL_HOURS = 12
DEMO_PASSWORD = os.environ.get("SENTINEL_DEMO_PASSWORD", "sentinel-demo")

ROLE_BY_TYPE = {
    "manufacturer": "serialization_lead",
    "wholesaler": "compliance_analyst",
    "pharmacy": "dispenser_manager",
}


def issue_token(conn, tenant_id: str) -> dict[str, Any]:
    tenant = one(conn, "SELECT * FROM tenants WHERE id = ?", (tenant_id,))
    if not tenant:
        raise HTTPException(status_code=404, detail="unknown trading partner")
    role = ROLE_BY_TYPE.get(tenant["type"], "analyst")
    expires = datetime.now(timezone.utc) + timedelta(hours=TOKEN_TTL_HOURS)
    payload = {
        "sub": f"analyst:{tenant['id']}",
        "tenant_id": tenant["id"],
        "tenant_name": tenant["name"],
        "tenant_type": tenant["type"],
        "role": role,
        "gln": tenant["gln"],
        "iat": int(datetime.now(timezone.utc).timestamp()),
        "exp": int(expires.timestamp()),
        "iss": "sentinel.local",
    }
    token = jwt.encode(payload, SECRET, algorithm=ALGORITHM)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires.isoformat().replace("+00:00", "Z"),
        "tenant": tenant,
        "role": role,
    }


def verify_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, SECRET, algorithms=[ALGORITHM], issuer="sentinel.local")
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token") from exc


def current_claims(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    return verify_token(authorization.split(" ", 1)[1].strip())


def current_tenant(claims: dict[str, Any] = Depends(current_claims)) -> TenantContext:
    return TenantContext(
        tenant_id=claims["tenant_id"],
        name=claims.get("tenant_name") or claims["tenant_id"],
        role=claims.get("role", "analyst"),
        gln=claims.get("gln", ""),
        tenant_type=claims.get("tenant_type", "analyst"),
    )
