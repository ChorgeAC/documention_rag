from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from scalar_fastapi import get_scalar_api_reference

from app import auth, db
from app.config import settings
from app.routers import approvals, auth as auth_router, chat, documents, feedback, metrics, platform, team


@asynccontextmanager
async def lifespan(_: FastAPI):
    auth.validate_config()
    db.open_pool()
    yield
    db.close_pool()


app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None, lifespan=lifespan)
STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(auth_router.router)
app.include_router(documents.router)
app.include_router(chat.router)
app.include_router(approvals.router)
app.include_router(feedback.router)
app.include_router(metrics.router)
app.include_router(team.router)
app.include_router(platform.router)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/scalar", include_in_schema=False)
def scalar():
    return get_scalar_api_reference(openapi_url=app.openapi_url, title=app.title)
