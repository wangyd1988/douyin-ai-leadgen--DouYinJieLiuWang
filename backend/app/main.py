"""FastAPI 入口：路由装配 + CORS + 启动建表/调度 + 前端静态托管。"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, select

from app.config import settings, has_deepseek
from app.db import init_db, engine
from app.models import LiveRoom, FgGroup, BroadcastPlan
from app.schemas import log  # noqa
from app.services.safety_guard import SafetyStateError
from app.routers import (auth, collect, videos, monitor, leads,
                          comments, dashboard, dm, settings as sys_settings,
                          cards, sensitive_words, accounts, proxy, messages,
                          auto_reply, broadcast, live_monitor, fan_group, export)
from app.services import (scheduler, live_monitor as live_svc,
                          fan_group_monitor as fg_svc, broadcast_engine,
                          auto_reply as auto_reply_svc)


def _reset_stale_runtime_states() -> None:
    """服务重启时重置上次异常退出遗留的运行中状态。"""
    with Session(engine) as s:
        for r in s.exec(select(LiveRoom).where(LiveRoom.status == "监控中")).all():
            r.status = "已停止"; s.add(r)
        for g in s.exec(select(FgGroup).where(FgGroup.status == "监控中")).all():
            g.status = "已停止"; s.add(g)
        for p in s.exec(select(BroadcastPlan).where(BroadcastPlan.status == "发送中")).all():
            p.status = "已暂停"; s.add(p)
        s.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    _reset_stale_runtime_states()
    log("=== 抖音AI意向客户截流获客系统 启动 ===", "info")
    log(f"DeepSeek 配置状态：{'已配置' if has_deepseek() else '未配置(将用关键词兜底)'}", "info")
    log(f"私信模式：真发（含去重/限频/二次确认护栏）", "info")
    if settings.enable_scheduler:
        scheduler.start_scheduler()
    yield
    await live_svc.monitor_manager.stop_all()
    await fg_svc.fan_group_manager.stop_all()
    await broadcast_engine.stop_all()
    auto_reply_svc.stop_message_polling()
    scheduler.stop_scheduler()


app = FastAPI(title="抖音AI意向客户截流获客系统", lifespan=lifespan)


@app.exception_handler(SafetyStateError)
async def safety_unavailable(_request, exc: SafetyStateError):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth, collect, videos, monitor, leads, comments, dashboard, dm, sys_settings,
          cards, sensitive_words, accounts, proxy, messages,
          auto_reply, broadcast, live_monitor, fan_group, export):
    app.include_router(r.router)


@app.get("/api/health")
def health():
    return {"ok": True, "deepseek": has_deepseek()}


# 前端构建产物托管（兼容 Vue Router history 模式刷新不 404）
_frontend = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if _frontend.exists() and (_frontend / "index.html").exists():
    _assets = _frontend / "assets"
    if _assets.exists():
        app.mount("/assets", StaticFiles(directory=str(_assets)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = (_frontend / full_path).resolve()
        if full_path and candidate.is_file() and str(candidate).startswith(str(_frontend.resolve())):
            return FileResponse(candidate)
        return FileResponse(_frontend / "index.html")
else:
    @app.get("/")
    def root():
        return {"msg": "后端运行中。前端请进入 frontend/ 执行 npm run dev",
                "docs": "/docs", "frontend_dev": "http://localhost:5173"}
