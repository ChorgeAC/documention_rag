import boto3
from botocore.config import Config

from app.config import settings


def client():
    kwargs = {"region_name": settings.aws_region,
              "config": Config(signature_version="s3v4", s3={"addressing_style": "virtual"})}
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        kwargs["aws_access_key_id"] = settings.aws_access_key_id
        kwargs["aws_secret_access_key"] = settings.aws_secret_access_key
    return boto3.client("s3", **kwargs)


def put_object(key: str, data: bytes, content_type: str) -> None:
    client().put_object(Bucket=settings.s3_bucket, Key=key, Body=data, ContentType=content_type,
                        ServerSideEncryption="AES256")
