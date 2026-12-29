import io
import os
import re
import uuid
import zipfile

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile

from starlette.concurrency import run_in_threadpool

from app import ingest_launcher, s3
from app.config import settings
from app.db import audit, get_conn
from app.deps import Principal, get_principal, require_admin

router = APIRouter(prefix="/documents", tags=["documents"])

ALLOWED = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
CHUNK = 1024 * 1024


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(name))


def _check_content(ext: str, data: bytes) -> None:
    """Verify the bytes really are the claimed type (not just the file extension)."""
    if ext == ".pdf":
        if not data.lstrip()[:5] == b"%PDF-":
            raise HTTPException(415, "File is not a valid PDF")
    elif ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" not in z.namelist():
                    raise ValueError
        except Exception:
            raise HTTPException(415, "File is not a valid .docx document")
    else:  # .txt / .md must be UTF-8 text
        if b"\x00" in data:
            raise HTTPException(415, "File is not a text file")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(415, "Text files must be UTF-8 encoded")


@router.post("/upload", status_code=201)
async def upload(request: Request, file: UploadFile = File(...), p: Principal = Depends(require_admin)):
    """Multipart upload: validate type and size, store in S3, create an 'uploaded' document row."""
    if not settings.s3_bucket:
        raise HTTPException(500, "S3_BUCKET is not configured")
    max_bytes = settings.max_upload_mb * 1024 * 1024

    # Reject early if the declared request size is already too big (cheap, before reading the body).
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes + 64 * 1024:
        raise HTTPException(413, f"File too large. Maximum is {settings.max_upload_mb} MB")

    filename = file.filename or ""
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED:
        raise HTTPException(415, f"Unsupported file type. Allowed: {', '.join(ALLOWED)}")

    # Read in chunks and stop as soon as the limit is exceeded (declared size can be faked).
    buf = bytearray()
    while chunk := await file.read(CHUNK):
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise HTTPException(413, f"File too large. Maximum is {settings.max_upload_mb} MB")
    data = bytes(buf)
    if not data:
        raise HTTPException(400, "File is empty")
    _check_content(ext, data)

    doc_id = uuid.uuid4()
    key = f"{p.tenant_id}/{doc_id}/{_safe(filename)}"
    content_type = ALLOWED[ext]
    s3.put_object(key, data, content_type)
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO documents (id, tenant_id, filename, content_type, size_bytes, s3_key, status, uploaded_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,'uploaded',%s)",
            (doc_id, p.tenant_id, filename, content_type, len(data), key, p.user_id),
        )
        audit(conn, p.tenant_id, "document.uploaded", p.user_id, "document", str(doc_id),
              {"filename": filename, "size_bytes": len(data)})
    # After the commit above, so the task can never look for a row that doesn't exist yet.
    await run_in_threadpool(ingest_launcher.launch, str(doc_id))
    return {"document_id": str(doc_id), "filename": filename, "size_bytes": len(data), "status": "uploaded"}


@router.get("")
def list_documents(p: Principal = Depends(get_principal)):
    with get_conn() as conn:
        return conn.execute(
            "SELECT id, filename, status, error, chunk_count, size_bytes, created_at, updated_at "
            "FROM documents WHERE tenant_id=%s AND status<>'deleted' ORDER BY created_at DESC LIMIT 200",
            (p.tenant_id,),
        ).fetchall()


@router.get("/{doc_id}/link")
def document_link(doc_id: uuid.UUID, page: int | None = Query(default=None, ge=1, le=100000),
                  p: Principal = Depends(get_principal)):
    """Short-lived (5 min) link to open the original file, used by the clickable citations in chat.
    For a PDF with ?page=N the link jumps to that page. Same visibility as chat: any member of the tenant."""
    if not settings.s3_bucket:
        raise HTTPException(503, "Document storage is not configured")
    with get_conn() as conn:
        row = conn.execute("SELECT filename, s3_key FROM documents WHERE id=%s AND tenant_id=%s AND status<>'deleted'",
                           (doc_id, p.tenant_id)).fetchone()
        if not row or not row["s3_key"]:
            raise HTTPException(404, "Document not found")
        audit(conn, p.tenant_id, "document.viewed", p.user_id, "document", str(doc_id), {"page": page})
    ext = os.path.splitext(row["filename"])[1].lower()
    url = s3.presigned_get_url(row["s3_key"], expires=300, attachment=ext == ".docx")
    if ext == ".pdf" and page:
        url += f"#page={page}"   # browsers' built-in PDF viewers jump to the page
    return {"url": url, "filename": row["filename"], "expires_in": 300}


@router.get("/{doc_id}")
def get_document(doc_id: uuid.UUID, p: Principal = Depends(get_principal)):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=%s AND tenant_id=%s", (doc_id, p.tenant_id)).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    return row
