"""Create (or reuse) the Cognito user pool, groups and app client for Atlas.

Run from D:\\RAG:  python scripts/setup_cognito.py
Needs AWS credentials allowed to call cognito-idp Create/List/Describe on user pools.
Prints the values to paste into .env. Safe to re-run: existing pool/client with the same names are reused.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import boto3

from app.config import settings

POOL_NAME = "atlas-users"
CLIENT_NAME = "atlas-web"
region = settings.cognito_region or settings.aws_region
kw = {"region_name": region}
if settings.aws_access_key_id and settings.aws_secret_access_key:
    kw.update(aws_access_key_id=settings.aws_access_key_id, aws_secret_access_key=settings.aws_secret_access_key)
idp = boto3.client("cognito-idp", **kw)


def find_pool():
    for page in idp.get_paginator("list_user_pools").paginate(MaxResults=60):
        for p in page["UserPools"]:
            if p["Name"] == POOL_NAME:
                return p["Id"]


pool_id = find_pool()
if pool_id:
    print(f"Reusing user pool {pool_id}")
else:
    pool_id = idp.create_user_pool(
        PoolName=POOL_NAME,
        UsernameAttributes=["email"],
        AutoVerifiedAttributes=["email"],
        AdminCreateUserConfig={"AllowAdminCreateUserOnly": True},      # invite-only: no self sign-up
        Policies={"PasswordPolicy": {"MinimumLength": 12, "RequireUppercase": True, "RequireLowercase": True,
                                     "RequireNumbers": True, "RequireSymbols": True,
                                     "TemporaryPasswordValidityDays": 7}},
        Schema=[{"Name": "tenant_id", "AttributeDataType": "String", "Mutable": True, "Required": False,
                 "StringAttributeConstraints": {"MinLength": "2", "MaxLength": "63"}}],
        AccountRecoverySetting={"RecoveryMechanisms": [{"Priority": 1, "Name": "verified_email"}]},
        MfaConfiguration="OFF",
    )["UserPool"]["Id"]
    print(f"Created user pool {pool_id}")

for group, desc in (("admin", "Tenant administrators (approvals, metrics)"), ("member", "Regular users")):
    try:
        idp.create_group(UserPoolId=pool_id, GroupName=group, Description=desc)
        print(f"Created group {group}")
    except idp.exceptions.GroupExistsException:
        pass

client_id = None
for c in idp.list_user_pool_clients(UserPoolId=pool_id, MaxResults=60)["UserPoolClients"]:
    if c["ClientName"] == CLIENT_NAME:
        client_id = c["ClientId"]
if client_id:
    print(f"Reusing app client {client_id}")
else:
    client_id = idp.create_user_pool_client(
        UserPoolId=pool_id, ClientName=CLIENT_NAME, GenerateSecret=False,
        ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"],
        PreventUserExistenceErrors="ENABLED",
        ReadAttributes=["email", "email_verified", "custom:tenant_id"],
        WriteAttributes=["name"],   # users must NOT be able to change their own email or tenant
        IdTokenValidity=60, AccessTokenValidity=60, RefreshTokenValidity=7,
        TokenValidityUnits={"IdToken": "minutes", "AccessToken": "minutes", "RefreshToken": "days"},
    )["UserPoolClient"]["ClientId"]
    print(f"Created app client {client_id}")

print("\nAdd to .env:\n")
print("AUTH_MODE=cognito")
print(f"COGNITO_USER_POOL_ID={pool_id}")
print(f"COGNITO_CLIENT_ID={client_id}")
print(f"COGNITO_REGION={region}")
