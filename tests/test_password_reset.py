"""Forgot-password flow: Cognito is faked, so no AWS and no emails are sent."""
import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import auth
from app.config import settings
from app.main import app


def _err(code, msg="x"):
    return ClientError({"Error": {"Code": code, "Message": msg}}, "op")


class FakeIdp:
    def __init__(self, forgot=None, confirm=None):
        self.forgot, self.confirm, self.calls = forgot, confirm, []

    def forgot_password(self, **kw):
        self.calls.append(("forgot", kw))
        if self.forgot:
            raise self.forgot
        return {"CodeDeliveryDetails": {}}

    def confirm_forgot_password(self, **kw):
        self.calls.append(("confirm", kw))
        if self.confirm:
            raise self.confirm
        return {}


@pytest.fixture
def idp(monkeypatch):
    f = FakeIdp()
    monkeypatch.setattr(auth, "_idp", lambda: f)
    return f


@pytest.mark.parametrize("code", ["UserNotFoundException", "InvalidParameterException",
                                  "NotAuthorizedException", "LimitExceededException"])
def test_forgot_never_reveals_whether_account_exists(monkeypatch, code):
    monkeypatch.setattr(auth, "_idp", lambda: FakeIdp(forgot=_err(code)))
    assert auth.forgot_password("a@b.com") is None  # same outcome as success


def test_forgot_throttling_is_reported(monkeypatch):
    monkeypatch.setattr(auth, "_idp", lambda: FakeIdp(forgot=_err("TooManyRequestsException")))
    with pytest.raises(HTTPException) as e:
        auth.forgot_password("a@b.com")
    assert e.value.status_code == 429


def test_reset_success_sends_code_and_password(idp):
    assert auth.reset_password("a@b.com", "123456", "Str0ng-Passw0rd!") == {"ok": True}
    kind, kw = idp.calls[0]
    assert kind == "confirm" and kw["Username"] == "a@b.com" and kw["ConfirmationCode"] == "123456"


@pytest.mark.parametrize("cognito_code,status,text", [
    ("CodeMismatchException", 400, "Invalid verification code"),
    ("UserNotFoundException", 400, "Invalid verification code"),   # same text: no enumeration
    ("ExpiredCodeException", 400, "expired"),
    ("InvalidPasswordException", 400, "policy msg"),
    ("TooManyFailedAttemptsException", 429, "Too many"),
])
def test_reset_error_mapping(monkeypatch, cognito_code, status, text):
    monkeypatch.setattr(auth, "_idp", lambda: FakeIdp(confirm=_err(cognito_code, "policy msg")))
    with pytest.raises(HTTPException) as e:
        auth.reset_password("a@b.com", "000000", "whatever12345")
    assert e.value.status_code == status and text in e.value.detail


def test_endpoints_respond_the_same_for_any_email(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "cognito")
    monkeypatch.setattr(auth, "_idp", lambda: FakeIdp(forgot=_err("UserNotFoundException")))
    c = TestClient(app)  # no `with`: skips startup (DB pool), these routes don't touch the DB
    r = c.post("/auth/forgot-password", json={"email": "Nobody@Example.com"})
    assert r.status_code == 200 and "If an account exists" in r.json()["message"]


def test_endpoints_disabled_in_dev_mode(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    c = TestClient(app)
    assert c.post("/auth/forgot-password", json={"email": "a@b.com"}).status_code == 404
    assert c.post("/auth/reset-password",
                  json={"email": "a@b.com", "code": "123456", "new_password": "12345678"}).status_code == 404
