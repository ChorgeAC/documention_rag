"""Text extraction and chunking. Pure functions, no network."""
import io
import re

CHUNK_CHARS = 1000     # ~250 tokens: small enough that one chunk covers one topic (page-sized chunks mixed topics
OVERLAP_CHARS = 150    # ~40 tokens   and scored too low in similarity search). Re-ingest documents after changing.
MIN_CHARS = 40         # drop tiny fragments


def extract_pages(filename: str, data: bytes) -> list[tuple[int | None, str]]:
    """Return [(page_number_or_None, text)]."""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("PDF is password-protected")
        return [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
    if ext == "docx":
        from docx import Document
        doc = Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs]
        for t in doc.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return [(None, "\n".join(parts))]
    if ext in ("txt", "md"):
        return [(None, data.decode("utf-8", errors="replace"))]
    raise ValueError(f"Unsupported file type: .{ext}")


def _clean(text: str) -> str:
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """Split on paragraph/sentence boundaries where possible, with overlap between chunks."""
    text = _clean(text)
    if not text:
        return []
    chunks, start, n = [], 0, len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            window = text[start:end]
            cut = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("\n"))
            if cut > size * 0.5:          # only cut at a boundary if it isn't too early
                end = start + cut + 1
        piece = text[start:end].strip()
        if len(piece) >= MIN_CHARS:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def build_chunks(filename: str, data: bytes) -> list[dict]:
    """[{text, page}] for a whole document, chunked per page so page numbers stay accurate."""
    out = []
    for page, text in extract_pages(filename, data):
        for c in chunk_text(text):
            out.append({"text": c, "page": page})
    return out
