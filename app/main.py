from fastapi import FastAPI
from scalar_fastapi import get_scalar_api_reference

from app.config import settings

app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/scalar", include_in_schema=False)
def scalar():
    return get_scalar_api_reference(openapi_url=app.openapi_url, title=app.title)
