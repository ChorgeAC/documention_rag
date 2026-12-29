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


def _converse_args(system: str, messages: list[dict], max_tokens: int, temperature: float) -> dict:
    return dict(
        modelId=settings.bedrock_chat_model,
        system=[{"text": system}],
        messages=[{"role": m["role"], "content": [{"text": m["text"]}]} for m in messages],
        inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},
    )


def converse(system: str, messages: list[dict], max_tokens: int = 800, temperature: float = 0.2) -> str:
    """Nova Lite chat. messages: [{'role': 'user'|'assistant', 'text': '...'}] starting with 'user'."""
    resp = client().converse(**_converse_args(system, messages, max_tokens, temperature))
    return resp["output"]["message"]["content"][0]["text"].strip()


def converse_stream(system: str, messages: list[dict], max_tokens: int = 800, temperature: float = 0.2):
    """Same call as converse(), but yields the answer text piece by piece as the model writes it.
    Needs the bedrock:InvokeModelWithResponseStream IAM permission (converse() needs only InvokeModel)."""
    resp = client().converse_stream(**_converse_args(system, messages, max_tokens, temperature))
    for event in resp["stream"]:
        delta = (event.get("contentBlockDelta") or {}).get("delta") or {}
        if delta.get("text"):
            yield delta["text"]
