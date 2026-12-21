"""Upload test (multipart). Server must be running.

Run:  python scripts/upload_test.py path\\to\\file.pdf [base_url]
"""
import sys
from pathlib import Path

import httpx

path = Path(sys.argv[1])
base = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
with path.open("rb") as f:
    r = httpx.post(f"{base}/documents/upload", files={"file": (path.name, f)}, timeout=120)
print(r.status_code, r.text)
