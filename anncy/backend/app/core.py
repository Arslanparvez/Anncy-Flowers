"""Shared infrastructure dependencies for Firebase, auth, audit, and counters.

Firebase and R2 clients are initialized lazily so importing the ASGI app does not
require secrets. A request that needs an unavailable service fails closed with a
clear 503 instead of using a development secret or an unauthenticated fallback.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any

import boto3
import firebase_admin
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials, firestore
from .config import settings

logger = logging.getLogger(__name__)
_bearer = HTTPBearer(auto_error=False)
_firebase_lock = threading.RLock()
_r2_lock = threading.RLock()
_app: firebase_admin.App | None = None
_db: Any | None = None
_r2: Any | None = None


def initialize_firebase() -> tuple[firebase_admin.App, Any]:
    """Initialize the Firebase Admin SDK once and return the app and Firestore."""
    global _app, _db
    with _firebase_lock:
        if _app is None or _db is None:
            try:
                try:
                    app_instance = firebase_admin.get_app()
                except ValueError:
                    if settings.firebase_service_account_json:
                        service_account = json.loads(settings.firebase_service_account_json)
                        if not isinstance(service_account, dict):
                            raise ValueError("FIREBASE_SERVICE_ACCOUNT_JSON must contain a JSON object")
                        cred = credentials.Certificate(service_account)
                    elif settings.firebase_credentials:
                        cred = credentials.Certificate(settings.firebase_credentials)
                    else:
                        cred = credentials.ApplicationDefault()
                    options = {"projectId": settings.firebase_project_id} if settings.firebase_project_id else None
                    app_instance = firebase_admin.initialize_app(cred, options=options)
                db_instance = firestore.client(app=app_instance)
                _app, _db = app_instance, db_instance
            except Exception as exc:
                logger.exception("Firebase Admin initialization failed")
                raise HTTPException(status_code=503, detail="Firebase services are not configured") from exc
        return _app, _db

def get_db() -> Any:
    return initialize_firebase()[1]


class _LazyFirestore:
    """Preserve repository imports without initializing Firebase during import."""
    def __getattr__(self, name: str) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            return getattr(get_db(), name)(*args, **kwargs)
        return call


db = _LazyFirestore()


def get_r2_client() -> Any:
    global _r2
    with _r2_lock:
        if _r2 is None:
            if not all((settings.r2_endpoint, settings.r2_access_key_id, settings.r2_secret_access_key)):
                raise HTTPException(status_code=503, detail="File storage is not configured")
            _r2 = boto3.client(
                "s3",
                endpoint_url=settings.r2_endpoint,
                aws_access_key_id=settings.r2_access_key_id,
                aws_secret_access_key=settings.r2_secret_access_key,
                region_name="auto",
            )
        return _r2


BUCKET = settings.r2_bucket


class _LazyR2:
    def __getattr__(self, name: str) -> Any:
        return getattr(get_r2_client(), name)


r2 = _LazyR2()


ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset({"*"}),
    "accountant": frozenset({"*"}),
    "user": frozenset({
        "dashboard.read", "sales.read", "sales.create", "pos.use",
        "inventory.read", "files.upload",
    }),
    # Backward-compatible names from earlier releases.
    "owner": frozenset({"*"}),
    "employee": frozenset({
        "dashboard.read", "sales.read", "sales.create", "pos.use",
        "inventory.read", "files.upload",
    }),
}


ROLE_ALIASES = {"owner": "admin", "employee": "user"}


def canonical_role(role: str) -> str:
    normalized = str(role or "").strip().lower()
    return ROLE_ALIASES.get(normalized, normalized)


def _service_unavailable(exc: Exception) -> HTTPException:
    logger.exception("Firebase request failed")
    return HTTPException(status_code=503, detail="Authentication service is temporarily unavailable")


def current_user(
    credentials_header: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict[str, Any]:
    """Verify Firebase ID token, then load current permissions from Firestore.

    Role and permission data from the client/token are deliberately not trusted.
    """
    if credentials_header is None or credentials_header.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer Firebase ID token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = credentials_header.credentials
    try:
        decoded = firebase_auth.verify_id_token(token, app=initialize_firebase()[0], check_revoked=True)
    except (firebase_auth.ExpiredIdTokenError, firebase_auth.RevokedIdTokenError, firebase_auth.InvalidIdTokenError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Firebase ID token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise _service_unavailable(exc)

    uid = decoded.get("uid")
    if not uid:
        raise HTTPException(status_code=401, detail="Firebase token has no user identity")
    try:
        snapshot = get_db().collection("users").document(uid).get()
    except Exception as exc:
        raise _service_unavailable(exc)
    if not snapshot.exists:
        raise HTTPException(status_code=403, detail="Application user profile is not provisioned")
    profile = snapshot.to_dict() or {}
    if profile.get("active", True) is not True:
        raise HTTPException(status_code=403, detail="User account is disabled")
    role = profile.get("role", "employee")
    role = canonical_role(role)
    if role not in ROLE_PERMISSIONS:
        logger.error("User profile %s has invalid role %r", uid, role)
        raise HTTPException(status_code=403, detail="User role is not configured")
    profile["id"] = uid
    profile["role"] = role
    # Business access remains general during MVP. Control-plane user management
    # uses a separate administrator dependency below.
    profile["access_mode"] = "mvp"
    profile["permissions"] = list(profile["permissions"] if "permissions" in profile else ROLE_PERMISSIONS[role])
    profile["branch_ids"] = list(profile.get("branch_ids") or profile.get("branches") or [])
    profile["channel_ids"] = list(profile.get("channel_ids") or profile.get("channels") or [])
    return profile


def is_admin(user: dict[str, Any]) -> bool:
    return canonical_role(str(user.get("role", ""))) == "admin"


def is_pricing_authorized(user: dict[str, Any]) -> bool:
    return canonical_role(str(user.get("role", ""))) in ("admin", "accountant")


def has_permission(user: dict[str, Any], permission: str) -> bool:
    if user.get("access_mode") == "mvp":
        return True
    if is_admin(user) or canonical_role(str(user.get("role", ""))) == "accountant":
        return True
    granted = set(user["permissions"] if "permissions" in user else ROLE_PERMISSIONS.get(user.get("role"), ()))
    return "*" in granted or permission in granted


def require_role(*roles: str):
    def dependency(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        allowed = {canonical_role(role) for role in roles}
        if canonical_role(str(user.get("role", ""))) not in allowed:
            raise HTTPException(status_code=403, detail="This role cannot perform this action")
        return user
    return dependency


def require_permission(permission: str):
    def dependency(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if not has_permission(user, permission):
            raise HTTPException(status_code=403, detail=f"Missing permission: {permission}")
        return user
    return dependency


def admin_only(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    return control_plane_admin(user)


def control_plane_admin(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    role = canonical_role(str(user.get("role", "")))
    if role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def can_use(user: dict[str, Any], channel_id: str, branch_id: str | None = None) -> bool:
    if user.get("access_mode") == "mvp":
        return True
    if user.get("role") in ("owner", "accountant"):
        return True
    channels = user.get("channel_ids", user.get("channels", []))
    branches = user.get("branch_ids", user.get("branches", []))
    return channel_id in channels and (branch_id is None or branch_id in branches)


def audit(user: dict[str, Any], action: str, ref: str, data: dict[str, Any] | None = None) -> None:
    """Write an append-only audit entry; do not include credentials or secrets."""
    try:
        get_db().collection("audit_logs").add({
            "actor_uid": user["id"],
            "action": action,
            "entity_ref": ref,
            "data": data or {},
            "created_at": firestore.SERVER_TIMESTAMP,
        })
    except Exception:
        logger.exception("Failed to write audit event %s for %s", action, ref)
        raise HTTPException(status_code=503, detail="Could not record required audit event")


