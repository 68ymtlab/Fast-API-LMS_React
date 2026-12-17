import asyncio
import secrets
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html, get_redoc_html
from fastapi.openapi.utils import get_openapi
from fastapi.security import HTTPBasic, HTTPBasicCredentials

# DB
from api.db import base

# Config
from api.core.config import settings

# Routers
from api.routers.users_router import users_router
from api.routers.subjects_router import subjects_router
from api.routers.courses_router import courses_router
from api.routers.lessons_router import lessons_router
from api.routers.progress_router import progress_router
from api.routers.assignments_router import assignments_router
from api.routers.announcements_router import announcements_router
from api.routers.tutor_router import tutor_router
from api.routers.tutor_source_page_router import tutor_source_page_router
from api.core.tutor_errors import register_tutor_error_handler
from api.routers.notes_router import notes_router

# ノートの処理待ちの列(裏で1件ずつ変換・採点する)
from api.services.notes_service import run_note_worker

app = FastAPI(
    title="Fast-API-LMS_API",
    version="1.0.0",
    description="LMSのバックエンドAPIです。",
    docs_url=None,
    redoc_url=None,
    openapi_url=None
)

# --- Docs Security (Basic Auth) ---
docs_security = HTTPBasic()

def get_docs_user(credentials: HTTPBasicCredentials = Depends(docs_security)):
    correct_username = secrets.compare_digest(credentials.username, settings.DOCS_USERNAME)
    correct_password = secrets.compare_digest(credentials.password, settings.DOCS_PASSWORD)
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect credentials for docs",
            headers={"WWW-Authenticate": "Basic"},
        )
    return True

# --- AI チューターのエラー（種類を表す code つき。フロントエンドが「メンテナンス中」を出し分ける）---
register_tutor_error_handler(app)

# --- CORS Middleware ---
# ALLOWED_ORIGINS: カンマ区切りで列挙。未設定時は開発用デフォルトを使用
# （旧名 CORS_ORIGINS もフォールバックで受け付ける。過去に .env 側と名前が
#   食い違い、本番設定が無視されて開発用デフォルトに落ちる事故があったため）
import os
_raw_origins = os.getenv("ALLOWED_ORIGINS") or os.getenv(
    "CORS_ORIGINS",
    "http://localhost:8080,http://localhost:8000,http://localhost:3000,http://localhost,http://127.0.0.1:8080,http://127.0.0.1:8000,http://127.0.0.1:3000"
)
origins = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# --- Routers ---
app.include_router(users_router, prefix="/api")
app.include_router(subjects_router, prefix="/api")
app.include_router(courses_router, prefix="/api")
app.include_router(lessons_router, prefix="/api")
app.include_router(progress_router, prefix="/api")
app.include_router(assignments_router, prefix="/api")
app.include_router(announcements_router, prefix="/api")
app.include_router(tutor_router, prefix="/api")
app.include_router(tutor_source_page_router, prefix="/api")
app.include_router(notes_router, prefix="/api")

# --- ノートの処理待ちの列 ---
# 起動したら裏で動かし続け、終了するときに止める。
# LMS が複数のプロセスで動いても、DBのロックで、処理は全体で同時に1件だけになる。
@app.on_event("startup")
async def start_note_worker():
    app.state.note_worker = asyncio.create_task(run_note_worker())

@app.on_event("shutdown")
async def stop_note_worker():
    task = getattr(app.state, "note_worker", None)
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

# --- Root Endpoint ---
@app.get("/", tags=["Root"])
async def read_root():
    return {"message": "Welcome to Fast-API-LMS API"}

# --- Protected Documentation Endpoints ---
docs_dependency = Depends(get_docs_user)

@app.get("/openapi.json", include_in_schema=False, dependencies=[docs_dependency])
async def get_open_api_endpoint():
    return get_openapi(title=app.title, version=app.version, routes=app.routes)

@app.get("/docs", include_in_schema=False, dependencies=[docs_dependency])
async def get_documentation():
    return get_swagger_ui_html(openapi_url="/openapi.json", title="docs")

@app.get("/redoc", include_in_schema=False, dependencies=[docs_dependency])
async def get_redoc_documentation():
    return get_redoc_html(openapi_url="/openapi.json", title="redoc")