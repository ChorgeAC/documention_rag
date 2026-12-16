"""Bedrock smoke test. Run from D:\\RAG:  python -m tests.bedrock_check  -> or:  python tests/bedrock.test.py"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import boto3

from app.config import settings


def client():
    kwargs = {"region_name": settings.aws_region}
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        kwargs["aws_access_key_id"] = settings.aws_access_key_id
        kwargs["aws_secret_access_key"] = settings.aws_secret_access_key
    return boto3.client("bedrock-runtime", **kwargs)


def test_embedding():
    resp = client().invoke_model(
        modelId=settings.bedrock_embed_model,
        body=json.dumps({"inputText": "hello world", "dimensions": settings.embed_dim, "normalize": True}),
    )
    vec = json.loads(resp["body"].read())["embedding"]
    assert len(vec) == settings.embed_dim
    print(f"embedding OK, dim={len(vec)}")


def test_chat():
    resp = client().converse(
        modelId=settings.bedrock_chat_model,
        messages=[{"role": "user", "content": [{"text": "Say hi in one word."}]}],
        inferenceConfig={"maxTokens": 50},
    )
    text = resp["output"]["message"]["content"][0]["text"]
    assert text
    print(f"chat OK: {text!r}")


if __name__ == "__main__":
    test_embedding()
    test_chat()
    print("Bedrock is working.")
