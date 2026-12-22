"""Server-side Cognito user management (needs AWS credentials with cognito-idp admin permissions)."""
import secrets
import string

import boto3
from botocore.exceptions import ClientError
from fastapi import HTTPException

from app.config import settings


def temp_password() -> str:
    pools = [string.ascii_uppercase, string.ascii_lowercase, string.digits, "!@#$%^&*-_"]
    chars = [secrets.choice(p) for p in pools] + [secrets.choice("".join(pools)) for _ in range(12)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _idp():
    kw = {"region_name": settings.cognito_region}
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        kw.update(aws_access_key_id=settings.aws_access_key_id, aws_secret_access_key=settings.aws_secret_access_key)
    return boto3.client("cognito-idp", **kw)


def invite(email: str, tenant_id: str, role: str) -> str | None:
    """Create a Cognito user in a tenant and group. Returns a temporary password only when
    INVITE_SHOW_PASSWORD is on (local testing); otherwise Cognito emails the invitation. No-op in dev mode."""
    assert role in ("admin", "member")
    if settings.auth_mode != "cognito":
        return None
    idp, pool = _idp(), settings.cognito_user_pool_id
    args = dict(UserPoolId=pool, Username=email,
                UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"},
                                {"Name": "custom:tenant_id", "Value": tenant_id}])
    shown = None
    if settings.invite_show_password:
        shown = temp_password()
        args.update(TemporaryPassword=shown, MessageAction="SUPPRESS")
    try:
        idp.admin_create_user(**args)
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if code == "UsernameExistsException":
            raise HTTPException(409, "A user with this email already exists")
        if code == "InvalidParameterException":
            raise HTTPException(400, "Invalid email address")
        raise HTTPException(502, f"Could not create the user ({code})")
    try:
        idp.admin_add_user_to_group(UserPoolId=pool, Username=email, GroupName=role)
    except ClientError as e:
        idp.admin_delete_user(UserPoolId=pool, Username=email)   # don't leave a user without a role
        raise HTTPException(502, f"Could not assign role ({e.response['Error']['Code']})")
    return shown


def set_enabled(email: str, enabled: bool) -> None:
    if settings.auth_mode != "cognito":
        return
    idp, pool = _idp(), settings.cognito_user_pool_id
    try:
        if enabled:
            idp.admin_enable_user(UserPoolId=pool, Username=email)
        else:
            idp.admin_disable_user(UserPoolId=pool, Username=email)
            idp.admin_user_global_sign_out(UserPoolId=pool, Username=email)   # revoke refresh tokens
    except ClientError as e:
        raise HTTPException(502, f"Could not update the user ({e.response['Error']['Code']})")
