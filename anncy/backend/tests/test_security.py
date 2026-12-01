from __future__ import annotations

from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app import core


class Snapshot:
    def __init__(self, data: dict | None):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return self._data


class UserDocument:
    def __init__(self, data: dict | None):
        self.snapshot = Snapshot(data)

    def get(self):
        return self.snapshot


class UsersCollection:
    def __init__(self, data: dict | None):
        self.data = data

    def document(self, uid: str):
        assert uid == "uid-1"
        return UserDocument(self.data)


class FakeDb:
    def __init__(self, data: dict | None):
        self.data = data

    def collection(self, name: str):
        assert name == "users"
        return UsersCollection(self.data)


@pytest.mark.parametrize(
    ("service_account_json", "credential_path", "certificate_source"),
    [
        ('{"type":"service_account"}', "local.json", {"type": "service_account"}),
        (None, "local.json", "local.json"),
        (None, None, None),
    ],
)
def test_firebase_initializes_from_environment_or_default(
    monkeypatch, service_account_json, credential_path, certificate_source,
):
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_JSON", raising=False)
    monkeypatch.delenv("FIREBASE_CRED", raising=False)
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    if service_account_json is not None:
        monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON", service_account_json)
    if credential_path is not None:
        monkeypatch.setenv("FIREBASE_CRED", credential_path)
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "test-project")
    monkeypatch.setattr(core, "settings", type(core.settings).from_env())
    monkeypatch.setattr(core, "_app", None)
    monkeypatch.setattr(core, "_db", None)
    monkeypatch.setattr(core.firebase_admin, "get_app", Mock(side_effect=ValueError))
    credential = object()
    certificate = Mock(return_value=credential)
    application_default = Mock(return_value=credential)
    initialize_app = Mock()
    firestore_client = Mock()
    monkeypatch.setattr(core.credentials, "Certificate", certificate)
    monkeypatch.setattr(core.credentials, "ApplicationDefault", application_default)
    monkeypatch.setattr(core.firebase_admin, "initialize_app", initialize_app)
    monkeypatch.setattr(core.firestore, "client", firestore_client)

    assert core.initialize_firebase() == (initialize_app.return_value, firestore_client.return_value)
    initialize_app.assert_called_once_with(credential, options={"projectId": "test-project"})
    if certificate_source is None:
        application_default.assert_called_once_with()
        certificate.assert_not_called()
    else:
        certificate.assert_called_once_with(certificate_source)
        application_default.assert_not_called()


def test_permission_checks_are_server_role_and_permission_based():
    employee = {"role": "employee", "permissions": ["pos.use"]}
    assert core.has_permission(employee, "pos.use")
    assert not core.has_permission(employee, "users.manage")
    assert not core.has_permission({"role": "employee", "permissions": []}, "pos.use")
    assert core.has_permission({"role": "owner", "permissions": []}, "users.manage")


def test_branch_and_channel_scope_is_enforced():
    employee = {"role": "employee", "channel_ids": ["ch-a"], "branch_ids": ["br-a"]}
    assert core.can_use(employee, "ch-a", "br-a")
    assert not core.can_use(employee, "ch-a", "br-b")
    assert not core.can_use(employee, "ch-b", "br-a")
    assert core.can_use({"role": "accountant"}, "any", "branch")


def test_missing_bearer_token_is_rejected_without_firebase_access():
    with pytest.raises(HTTPException) as exc:
        core.current_user(None)
    assert exc.value.status_code == 401


def test_firestore_profile_is_authoritative_not_token_role(monkeypatch):
    monkeypatch.setattr(core, "initialize_firebase", lambda: (object(), object()))
    monkeypatch.setattr(core, "get_db", lambda: FakeDb({
        "role": "owner",
        "active": True,
        "permissions": ["*"],
        "branch_ids": ["br-a"],
    }))
    monkeypatch.setattr(
        core.firebase_auth,
        "verify_id_token",
        lambda token, **kwargs: {"uid": "uid-1", "role": "employee"},
    )
    user = core.current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials="signed-token"))
    assert user["id"] == "uid-1"
    assert user["role"] == "owner"
    assert user["branch_ids"] == ["br-a"]


def test_disabled_firestore_profile_is_denied(monkeypatch):
    monkeypatch.setattr(core, "initialize_firebase", lambda: (object(), object()))
    monkeypatch.setattr(core, "get_db", lambda: FakeDb({"role": "employee", "active": False}))
    monkeypatch.setattr(core.firebase_auth, "verify_id_token", lambda token, **kwargs: {"uid": "uid-1"})
    with pytest.raises(HTTPException) as exc:
        core.current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials="signed-token"))
    assert exc.value.status_code == 403
