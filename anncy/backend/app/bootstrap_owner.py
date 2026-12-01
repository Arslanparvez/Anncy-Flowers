"""One-time trusted CLI to create the initial Firebase Auth owner.

Run from backend/: python -m app.bootstrap_owner
Never expose this operation as a public HTTP endpoint.
"""
from __future__ import annotations

from getpass import getpass

from firebase_admin import auth as firebase_auth, firestore

from .core import initialize_firebase


def main() -> None:
    email = input("Owner email: ").strip()
    name = input("Owner name: ").strip()
    password = getpass("Owner password (minimum 12 characters): ")
    confirmation = getpass("Confirm password: ")
    if not email or not name:
        raise SystemExit("Email and name are required")
    if len(password) < 12:
        raise SystemExit("Password must contain at least 12 characters")
    if password != confirmation:
        raise SystemExit("Passwords do not match")

    app, db = initialize_firebase()
    identity = firebase_auth.create_user(
        email=email,
        password=password,
        display_name=name,
        disabled=False,
        app=app,
    )
    profile = {
        "email": email,
        "name": name,
        "role": "owner",
        "active": True,
        "branch_ids": [],
        "channel_ids": [],
        "permissions": ["*"],
        "created_at": firestore.SERVER_TIMESTAMP,
        "created_by": "bootstrap",
        "updated_at": firestore.SERVER_TIMESTAMP,
    }
    try:
        batch = db.batch()
        batch.create(db.collection("users").document(identity.uid), profile)
        batch.create(db.collection("audit_logs").document(), {
            "actor_uid": "bootstrap",
            "action": "user.bootstrap_owner",
            "entity_ref": identity.uid,
            "data": {"role": "owner"},
            "created_at": firestore.SERVER_TIMESTAMP,
        })
        batch.commit()
    except Exception:
        try:
            firebase_auth.delete_user(identity.uid, app=app)
        except Exception:
            pass
        raise
    print(f"Created initial owner profile for {email} (uid: {identity.uid}).")


if __name__ == "__main__":
    main()
