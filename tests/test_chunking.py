from worker.extract import build_chunks, chunk_text


def test_short_text_single_chunk():
    t = "Employees get 20 days of paid annual leave per calendar year."
    assert chunk_text(t) == [t]


def test_long_text_splits_with_overlap():
    para = "Leave policy sentence number one. " * 400
    chunks = chunk_text(para, size=1000, overlap=200)
    assert len(chunks) > 1
    assert all(len(c) <= 1000 for c in chunks)
    assert chunks[1][:50] in chunks[0]  # overlap carries context forward


def test_empty_and_tiny():
    assert chunk_text("   \n\n ") == []
    assert chunk_text("hi") == []


def test_txt_build():
    out = build_chunks("policy.txt", b"Remote work is allowed up to three days a week with manager approval.")
    assert out and out[0]["page"] is None


def test_unsupported():
    import pytest
    with pytest.raises(ValueError):
        build_chunks("a.exe", b"x")
