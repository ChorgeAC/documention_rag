"""Streaming chat: the generate node, the Bedrock fallback, the output guard and the /chat/stream endpoint.
No AWS and no database: Bedrock calls and the graph are replaced by stubs.

    pytest tests/test_stream.py
"""
import json

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from langgraph.graph import END, StateGraph

from app.agent import graph as g
from app.config import settings
from app.main import app

CHUNKS = [
    {"doc_id": "d1", "filename": "Handbook.pdf", "chunk_idx": 3, "page": 8, "score": 0.41, "text": "Casual leave is 15 days."},
    {"doc_id": "d2", "filename": "Policy.pdf", "chunk_idx": 1, "page": None, "score": 0.30, "text": "x" * 5000},
]


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "no"}}, "ConverseStream")


def _run_generate(monkeypatch, pieces):
    """Run only the generate node inside a tiny graph and collect (custom events, final state)."""
    monkeypatch.setattr(g.bedrock, "converse_stream", lambda *a, **k: iter(pieces))
    b = StateGraph(g.State)
    b.add_node("generate", g.generate)
    b.set_entry_point("generate")
    b.add_edge("generate", END)
    events, final = [], None
    state = {"chunks": CHUNKS, "question": "q", "standalone": "q", "history": [], "started": 0.0, "timings": {}}
    for mode, payload in b.compile().stream(state, stream_mode=["custom", "values"]):
        if mode == "custom":
            events.append(payload)
        else:
            final = payload
    return events, final


# ---- _stream_answer -----------------------------------------------------------------------------------------
def test_stream_answer_emits_each_piece_and_returns_text(monkeypatch):
    monkeypatch.setattr(g.bedrock, "converse_stream", lambda *a, **k: iter(["Hel", "lo ", "[1]"]))
    got = []
    assert g._stream_answer("sys", [], got.append) == "Hello [1]"
    assert got == ["Hel", "lo ", "[1]"]


def test_stream_answer_falls_back_when_streaming_is_not_permitted(monkeypatch):
    def denied(*a, **k):
        raise _client_error("AccessDeniedException")
        yield  # pragma: no cover - makes this a generator, like the real function

    monkeypatch.setattr(g.bedrock, "converse_stream", denied)
    monkeypatch.setattr(g.bedrock, "converse", lambda *a, **k: "full answer")
    got = []
    assert g._stream_answer("sys", [], got.append) == "full answer"
    assert got == ["full answer"]


def test_stream_answer_does_not_hide_other_errors(monkeypatch):
    def throttled(*a, **k):
        raise _client_error("ThrottlingException")
        yield  # pragma: no cover

    monkeypatch.setattr(g.bedrock, "converse_stream", throttled)
    with pytest.raises(ClientError):
        g._stream_answer("sys", [], lambda p: None)


def test_stream_answer_error_after_text_started_is_raised_not_retried(monkeypatch):
    def broken(*a, **k):
        yield "partial"
        raise _client_error("AccessDeniedException")

    monkeypatch.setattr(g.bedrock, "converse_stream", broken)
    monkeypatch.setattr(g.bedrock, "converse", lambda *a, **k: pytest.fail("must not call the model twice"))
    with pytest.raises(ClientError):
        g._stream_answer("sys", [], lambda p: None)


# ---- generate node ------------------------------------------------------------------------------------------
def test_generate_sends_sources_first_then_deltas(monkeypatch):
    events, final = _run_generate(monkeypatch, ["Casual leave is 15 days ", "[1]."])
    assert [e["type"] for e in events] == ["status", "sources", "delta", "delta"]
    assert events[1]["sources"][0]["text"] == "Casual leave is 15 days."
    assert len(events[1]["sources"][1]["text"]) == g.SNIPPET_CHARS      # long passages are cut for the UI
    assert "".join(e["text"] for e in events if e["type"] == "delta") == "Casual leave is 15 days [1]."
    assert final["answer"] == "Casual leave is 15 days [1]."
    assert final["event"] == "chat.answered"
    assert [x["n"] for x in final["sources"]] == [1]                 # only the cited passage is kept for the UI
    assert [x["n"] for x in final["retrieved"]] == [1, 2]            # everything retrieved, for the evaluation
    assert "text" not in final["retrieved"][0]
    assert isinstance(final["first_token_ms"], int)


def test_generate_stops_showing_text_that_trips_the_output_guard(monkeypatch):
    events, final = _run_generate(monkeypatch, ["The key is ", "AKIA", "ABCDEFGHIJKLMNOP", " ok"])
    shown = "".join(e["text"] for e in events if e["type"] == "delta")
    assert "ABCDEFGHIJKLMNOP" not in shown and shown.startswith("The key is")
    # the full text is still returned so output_guard (the next node) can block and replace it
    assert "AKIAABCDEFGHIJKLMNOP" in final["answer"]


def test_generate_without_citations_keeps_the_top_three(monkeypatch):
    many = [{**CHUNKS[0], "chunk_idx": i} for i in range(6)]
    monkeypatch.setattr(g.bedrock, "converse_stream", lambda *a, **k: iter(["An answer with no citations."]))
    b = StateGraph(g.State)
    b.add_node("generate", g.generate)
    b.set_entry_point("generate")
    b.add_edge("generate", END)
    out = b.compile().invoke({"chunks": many, "question": "q", "standalone": "q", "started": 0.0, "timings": {}})
    assert [x["n"] for x in out["sources"]] == [1, 2, 3] and len(out["retrieved"]) == 6


def test_cited_keeps_original_numbers():
    src = [{"n": i} for i in range(1, 9)]
    assert [x["n"] for x in g._cited(src, "Yes [4]. Also [1][5].")] == [1, 4, 5]
    assert [x["n"] for x in g._cited(src, "Mentions [99] only")] == [1, 2, 3]


def test_generate_refusal_drops_sources(monkeypatch):
    events, final = _run_generate(monkeypatch, ["I could not find this in the documents [1]."])
    assert final["sources"] == [] and final["event"] == "chat.no_context"
    assert len(final["retrieved"]) == 2          # what was retrieved is still reported, so a refusal can be diagnosed
    assert final["answer"] == "I could not find this in the documents."   # the stray citation is removed


def test_plain_invoke_still_works_without_a_stream_consumer(monkeypatch):
    """POST /chat runs the graph with invoke(); the stream writer must then be a harmless no-op."""
    monkeypatch.setattr(g.bedrock, "converse_stream", lambda *a, **k: iter(["ok"]))
    b = StateGraph(g.State)
    b.add_node("generate", g.generate)
    b.set_entry_point("generate")
    b.add_edge("generate", END)
    out = b.compile().invoke({"chunks": CHUNKS, "question": "q", "standalone": "q", "started": 0.0, "timings": {}})
    assert out["answer"] == "ok"


# ---- /chat/stream endpoint ------------------------------------------------------------------------------------
@pytest.fixture()
def dev_client(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    return TestClient(app)


def _lines(resp):
    return [json.loads(x) for x in resp.text.splitlines() if x.strip()]


def test_stream_endpoint_sends_one_json_object_per_line(dev_client, monkeypatch):
    seen = {}

    def fake_stream(tenant, user, question, cid):
        seen.update(tenant=tenant, user=user, question=question, cid=cid)
        yield {"type": "sources", "sources": []}
        yield {"type": "delta", "text": "Hi"}
        yield {"type": "done", "answer": "Hi", "sources": [], "conversation_id": "c", "message_id": "m"}

    monkeypatch.setattr(g, "stream", fake_stream)
    r = dev_client.post("/chat/stream", json={"message": "  hello  "},
                        headers={"X-Tenant-Id": "acme", "X-User-Id": "u1", "X-Role": "member"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/x-ndjson")
    assert r.headers["cache-control"] == "no-cache"
    assert [e["type"] for e in _lines(r)] == ["sources", "delta", "done"]
    assert seen == {"tenant": "acme", "user": "u1", "question": "hello", "cid": None}   # identity comes from the principal


def test_stream_endpoint_reports_a_failure_in_band_without_internals(dev_client, monkeypatch):
    def boom(*a, **k):
        yield {"type": "delta", "text": "Hi"}
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(g, "stream", boom)
    r = dev_client.post("/chat/stream", json={"message": "hello"})
    events = _lines(r)
    assert events[-1]["type"] == "error"
    assert "secret" not in r.text


def test_stream_endpoint_validates_the_message(dev_client):
    assert dev_client.post("/chat/stream", json={"message": ""}).status_code == 422


# ---- signed document link (clickable citations) ---------------------------------------------------------------
def test_presigned_link_is_built_locally_and_short_lived(monkeypatch):
    from app import s3
    monkeypatch.setattr(settings, "s3_bucket", "test-bucket")
    monkeypatch.setattr(settings, "aws_access_key_id", "AKIAFAKEFAKEFAKEFAKE")
    monkeypatch.setattr(settings, "aws_secret_access_key", "fake-secret")
    monkeypatch.setattr(settings, "aws_region", "ap-southeast-2")
    url = s3.presigned_get_url("t1/doc1/Handbook.pdf", expires=300)
    assert url.startswith("https://test-bucket.s3.ap-southeast-2.amazonaws.com/t1/doc1/Handbook.pdf?")
    assert "X-Amz-Expires=300" in url and "response-content-disposition=inline" in url
    assert "attachment" in s3.presigned_get_url("t1/doc1/a.docx", attachment=True)


def test_generation_is_deterministic_and_has_no_date_line(monkeypatch):
    seen = {}

    def fake_stream(system, messages, **kw):
        seen["temperature"], seen["text"] = kw.get("temperature"), messages[0]["text"]
        return iter(["ok"])

    monkeypatch.setattr(g.bedrock, "converse_stream", fake_stream)
    _run_generate(monkeypatch, ["unused"])          # installs its own stub, replaced just below
    monkeypatch.setattr(g.bedrock, "converse_stream", fake_stream)
    b = StateGraph(g.State)
    b.add_node("generate", g.generate)
    b.set_entry_point("generate")
    b.add_edge("generate", END)
    b.compile().invoke({"chunks": CHUNKS, "question": "q", "standalone": "q", "started": 0.0, "timings": {}})
    assert seen["temperature"] == settings.generation_temperature == 0.0
    # a "Today's date" line made the model answer only for the current year (tested on two holiday calendars)
    assert "date" not in seen["text"].lower().split("context:")[0] and seen["text"].startswith("Context:")
