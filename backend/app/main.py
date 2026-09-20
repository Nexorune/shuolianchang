from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.errors import register_error_handlers
from app.services.analysis import recover_interrupted_jobs


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "recordings").mkdir(parents=True, exist_ok=True)
    with SessionLocal() as session:
        recover_interrupted_jobs(session)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title="表达练习教练 API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url=None,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Client-Id"],
    )
    register_error_handlers(application)
    application.include_router(router)
    return application


app = create_app()
