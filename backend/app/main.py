"""FastAPI 入口：路由装配 + CORS + 启动建表/调度 + 前端静态托管。"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import settings, has_deepseek
from app.db import init_db
from app.schemas import log  # noqa
from app.routers import (auth, collect, videos, monitor, leads,
                          comments, dashboard, dm, settings as sys_settings)
from app.services import scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    log("=== 抖音AI意向客户截流获客系统 启动 ===", "info")
    log(f"DeepSeek 配置状态：{'已配置' if has_deepseek() else '未配置(将用关键词兜底)'}", "info")
    log(f"私信模式：真发（含去重/限频/二次确认护栏）", "info")
    if settings.enable_scheduler:
        scheduler.start_scheduler()
    yield
    scheduler.stop_scheduler()


app = FastAPI(title="抖音AI意向客户截流获客系统", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth, collect, videos, monitor, leads, comments, dashboard, dm, sys_settings):
    app.include_router(r.router)


@app.get("/api/health")
def health():
    return {"ok": True, "deepseek": has_deepseek()}


# 前端构建产物托管（npm run build 后）
_frontend = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if _frontend.exists():
    app.mount("/", StaticFiles(directory=str(_frontend), html=True), name="frontend")
else:
    @app.get("/")
    def root():
        return {"msg": "后端运行中。前端请进入 frontend/ 执行 npm run dev",
                "docs": "/docs", "frontend_dev": "http://localhost:5173"}
