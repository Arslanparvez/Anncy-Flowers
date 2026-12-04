"""Firebase-token authentication and application-user administration."""
from __future__ import annotations

import logging
from typing import Literal, Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from firebase_admin import auth as firebase_auth, firestore
from firebase_admin.exceptions import FirebaseError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ..core import ROLE_PERMISSIONS, control_plane_admin as admin_only, audit, current_user, get_db

router = APIRouter(tags=["auth"])
logger = logging.getLogger(__name__)

Role = Literal["admin", "accountant", "user"]


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifier: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
    password: Annotated[str, StringConstraints(min_length=12, max_length=128)]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    role: Role = "user"
    branch_ids: list[str] = Field(default_factory=list, max_length=200)
    channel_ids: list[str] = Field(default_factory=list, max_length=200)
    permissions: list[str] | None = Field(default=None, max_length=100)


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    role: Role | None = None
    active: bool | None = None
    branch_ids: list[str] | None = Field(default=None, max_length=200)
    channel_ids: list[str] | None = Field(default=None, max_length=200)
    permissions: list[str] | None = Field(default=None, max_length=100)


@router.get("/auth/me")
def me(user: dict = Depends(current_user)):
    """Return the current server-authoritative application profile."""
    return {key: value for key, value in user.items() if key not in {"password", "password_hash"}}


@router.get("/users")
def list_users(user: dict = Depends(admin_only)):
    del user
    secrets = {"password", "password_hash", "token", "refresh_token"}
    return [
        {"id": row.id, **{key: value for key, value in (row.to_dict() or {}).items() if key not in secrets}}
        for row in get_db().collection("users").stream()
    ]


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, actor: dict = Depends(admin_only)):
    """Create a Firebase identity and matching application profile.

    Firebase Auth and Firestore cannot share a transaction; if profile creation
    fails, the newly created Auth identity is deleted as a compensating action.
    """
    normalized_email = login_email(body.identifier)
    try:
        identity = firebase_auth.create_user(
            email=normalized_email,
            password=body.password,
            display_name=body.name,
            disabled=False,
        )
    except firebase_auth.EmailAlreadyExistsError:
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    except FirebaseError as exc:
        logger.exception("Firebase Auth user creation failed")
        raise HTTPException(status_code=503, detail="Could not create user identity") from exc

    profile = {
        "email": normalized_email,
        "identifier": body.identifier.strip().lower(),
        "name": body.name,
        "role": body.role,
        "active": True,
        "branch_ids": body.branch_ids,
        "channel_ids": body.channel_ids,
        "permissions": body.permissions if body.permissions is not None else sorted(ROLE_PERMISSIONS[body.role]),
        "created_at": firestore.SERVER_TIMESTAMP,
        "created_by": actor["id"],
        "updated_at": firestore.SERVER_TIMESTAMP,
    }
    try:
        get_db().collection("users").document(identity.uid).create(profile)
    except Exception as exc:
        try:
            firebase_auth.delete_user(identity.uid)
        except FirebaseError:
            logger.exception("Could not roll back newly created Firebase identity %s", identity.uid)
        logger.exception("Could not create Firestore profile for %s", identity.uid)
        raise HTTPException(status_code=503, detail="Could not provision user profile") from exc
    audit(actor, "user.create", identity.uid, {"role": body.role})
    return {"id": identity.uid, "identifier": body.identifier.strip().lower(), "email": normalized_email, "role": body.role}


@router.patch("/users/{uid}")
def update_user(uid: str, body: UserUpdate, actor: dict = Depends(admin_only)):
    if uid == actor["id"] and body.active is False:
        raise HTTPException(status_code=409, detail="You cannot disable your own account")
    ref = get_db().collection("users").document(uid)
    snapshot = ref.get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail="User not found")
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="At least one field must be provided")
    if "active" in changes:
        try:
            firebase_auth.update_user(uid, disabled=not changes["active"])
        except firebase_auth.UserNotFoundError:
            raise HTTPException(status_code=404, detail="Firebase identity not found")
        except FirebaseError as exc:
            logger.exception("Could not update Firebase Auth status for %s", uid)
            raise HTTPException(status_code=503, detail="Could not update user identity") from exc
    changes["updated_at"] = firestore.SERVER_TIMESTAMP
    changes["updated_by"] = actor["id"]
    ref.update(changes)
    audit(actor, "user.update", uid, {key: value for key, value in changes.items() if key not in {"updated_at"}})
    return {"ok": True}


@router.delete("/users/{uid}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_user(uid: str, actor: dict = Depends(admin_only)):
    if uid == actor["id"]:
        raise HTTPException(status_code=409, detail="You cannot disable your own account")
    ref = get_db().collection("users").document(uid)
    if not ref.get().exists:
        raise HTTPException(status_code=404, detail="User not found")
    try:
        firebase_auth.update_user(uid, disabled=True)
    except firebase_auth.UserNotFoundError:
        # Still deactivate the app profile; a missing Auth identity must not
        # leave an orphaned enabled application account.
        logger.warning("Firebase identity %s already missing", uid)
    except FirebaseError as exc:
        raise HTTPException(status_code=503, detail="Could not disable Firebase identity") from exc
    ref.update({"active": False, "updated_at": firestore.SERVER_TIMESTAMP, "updated_by": actor["id"]})
    audit(actor, "user.deactivate", uid)
    return None


def login_email(identifier: str) -> str:
    value = identifier.strip().lower()
    if not value:
        raise HTTPException(status_code=422, detail="Username or email is required")
    return value if "@" in value else f"{value}@anncy.local"
