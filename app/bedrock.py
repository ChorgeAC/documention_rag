import json

import boto3
from botocore.config import Config

from app.config import settings

_client = None


def client():
    global _client
    if _client is None:
        kwargs = {"region_name": settings.aws_region,
                  "config": Config(retries={"max_attempts": 8, "mode": "adaptive"}, read_timeout=60)}
        if settings.aws_access_key_id and settings.aws_secret_access_key:
            kwargs["aws_access_key_id"] = settings.aws_access_key_id
            kwargs["aws_secret_access_key"] = settings.aws_secret_access_key
        _client = boto3.client("bedrock-runtime", **kwargs)
    return _client


def embed(text: str) -> list[float]:
    """Titan Text Embeddings V2 vector for one text (Titan limit is ~8k tokens per input)."""
    resp = client().invoke_model(
        modelId=settings.bedrock_embed_model,
        body=json.dumps({"inputText": text, "dimensions": settings.embed_dim, "normalize": True}),
    )
    return json.loads(resp["body"].read())["embedding"]


def converse(system: str, messages: list[dict], max_tokens: int = 800, temperature: float = 0.2) -> str:
    """Nova Lite chat. messages: [{'role': 'user'|'assistant', 'text': '...'}] starting with 'user'."""
    resp = client().converse(
        modelId=settings.bedrock_chat_model,
        system=[{"text": system}],
        messages=[{"role": m["role"], "content": [{"text": m["text"]}]} for m in messages],
        inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
    )
    return resp["output"]["message"]["content"][0]["text"].strip()
