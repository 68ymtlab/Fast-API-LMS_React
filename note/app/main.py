from __future__ import annotations

from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .auth import expected_token, require_token
from .config import settings
from .database import Base, engine
from .routers import documents, files, models


def create_app() -> FastAPI:
    # トークンが未設定のまま起動すると、認証のない状態になるため、起動自体を止める
    if not expected_token():
        raise RuntimeError("AI_SERVER_TOKEN が未設定です。note/.env に設定してください。")

    Base.metadata.create_all(bind=engine)

    app = FastAPI(title="NoteVLM API")

    origins = (
        ["*"]
        if settings.frontend_origin == "*"
        else [origin.strip() for origin in settings.frontend_origin.split(",") if origin.strip()]
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def limit_upload_size(request: Request, call_next):
        if request.method in {"POST", "PUT"}:
            content_length = request.headers.get("content-length")
            if content_length and int(content_length) > settings.max_upload_size_mb * 1024 * 1024:
                return JSONResponse(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    content={"detail": "Upload too large"},
                )
        return await call_next(request)

    # /api 以下は、すべてトークン必須(/health だけは、コンテナの死活確認のため除く)
    auth = [Depends(require_token)]
    app.include_router(files.router, prefix="/api", dependencies=auth)
    app.include_router(documents.router, prefix="/api", dependencies=auth)
    app.include_router(models.router, prefix="/api", dependencies=auth)

    @app.get("/health", tags=["system"])
    async def health():
        return {"status": "ok"}

    return app


app = create_app()