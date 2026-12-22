"""Create a tenant (if new) and an invited user in Cognito.

Run from D:\\RAG:
    python scripts/create_user.py --email alice@acme.com --tenant acme --role admin
Prints a temporary password; the user must choose a new one at first login. No email is sent.
Needs AWS credentials allowed to call cognito-idp AdminCreateUser / AdminAddUserToGroup.
"""
import argparse
import re
import secrets
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import boto3
import psycopg

from app.config import settings


def temp_password() -> str:
    pools = [string.ascii_uppercase, string.ascii_lowercase, string.digits, "!@#$%^&*-_"]
    chars = [secrets.choice(p) for p in pools] + [secrets.choice("".join(pools)) for _ in range(12)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--tenant", required=True, help="lowercase letters, digits, hyphens (e.g. acme)")
    ap.add_argument("--role", choices=["super_admin", "admin", "member"], default="member")
    ap.add_argument("--tenant-name", help="display name for a new tenant")
    a = ap.parse_args()
    email, tenant = a.email.strip().lower(), a.tenant.strip().lower()
    if a.role == "super_admin":
        tenant = "atlas-platform"
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,62}$", tenant):
        sys.exit("tenant must be 2-63 chars: lowercase letters, digits, hyphens")
    if not (settings.cognito_user_pool_id):
        sys.exit("COGNITO_USER_POOL_ID is empty in .env (run scripts/setup_cognito.py first)")

    with psycopg.connect(settings.database_url, sslmode="require") as conn:
        conn.execute("INSERT INTO tenants (id, name) VALUES (%s,%s) ON CONFLICT (id) DO NOTHING",
                     (tenant, a.tenant_name or tenant))
    print(f"Tenant '{tenant}' ready")

    kw = {"region_name": settings.cognito_region}
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        kw.update(aws_access_key_id=settings.aws_access_key_id, aws_secret_access_key=settings.aws_secret_access_key)
    idp = boto3.client("cognito-idp", **kw)
    if a.role == "super_admin":
        existing = idp.list_users_in_group(UserPoolId=settings.cognito_user_pool_id, GroupName="super_admin")["Users"]
        if existing:
            sys.exit("A super admin already exists. There must be only one.")
    pw = temp_password()
    idp.admin_create_user(
        UserPoolId=settings.cognito_user_pool_id, Username=email, TemporaryPassword=pw, MessageAction="SUPPRESS",
        UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"},
                        {"Name": "custom:tenant_id", "Value": tenant}])
    idp.admin_add_user_to_group(UserPoolId=settings.cognito_user_pool_id, Username=email, GroupName=a.role)
    with psycopg.connect(settings.database_url, sslmode="require") as conn:
        conn.execute("INSERT INTO users (tenant_id,email,role,invited_by) VALUES (%s,%s,%s,'script') ON CONFLICT (email) DO NOTHING",
                     (tenant, email, a.role))
    print(f"\nCreated {a.role} {email} in tenant '{tenant}'\nTemporary password: {pw}\n(shown once; user sets a new password at first login)")


if __name__ == "__main__":
    main()
