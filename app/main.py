import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import __version__
from app.api.etf_scouting_routes import etf_scouting_router
from app.api.routes import router
from app.config import ROOT_DIR, get_settings
from app.database import run_migrations

settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)sZ %(levelname)s %(name)s %(message)s",
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    run_migrations()
    yield


app = FastAPI(
    title="Macro Sector & Stock Analyzer",
    version=__version__,
    description="Ricerca macro, ranking settoriale e shortlist auditabile. Non è consulenza finanziaria.",
    lifespan=lifespan,
)
app.include_router(router)
app.include_router(etf_scouting_router)
app.mount("/static", StaticFiles(directory=ROOT_DIR / "app" / "static"), name="static")
templates = Jinja2Templates(directory=ROOT_DIR / "app" / "templates")
SERVICE_STARTED_AT = datetime.now(timezone.utc).isoformat()


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"version": __version__, "demo_mode": settings.demo_mode},
    )


@app.get("/etf-scouting", response_class=HTMLResponse, include_in_schema=False)
def etf_scouting_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="etf_scouting.html",
        context={"version": __version__},
    )


@app.get("/api/service-health", include_in_schema=False)
def service_health() -> dict[str, object]:
    return {
        "schema": "local-service-health/v1",
        "service_id": "macro-sector-stock-analyzer",
        "status": "ok",
        "version": __version__,
        "pid": os.getpid(),
        "host": settings.app_host,
        "port": settings.app_port,
        "started_at": SERVICE_STARTED_AT,
    }
