"""数据看板：统计卡片 + SSE 实时日志。"""
import asyncio
import json
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends
from sqlmodel import Session, select, func
from sse_starlette.sse import EventSourceResponse

from app.db import get_session
from app.models import Video, Comment, Lead, Group, RunLog, DMLog
from app.schemas import bus

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/stats")
def stats(s: Session = Depends(get_session)):
    today = datetime.now().date()
    today_leads = s.exec(
        select(Lead).where(Lead.collected_at >= datetime.combine(today, datetime.min.time()))
    ).all()
    return {
        "pending_videos": s.exec(select(func.count(Video.id)).where(Video.status == "待筛选")).first(),
        "monitoring_videos": s.exec(select(func.count(Video.id)).where(Video.status == "监控中")).first(),
        "today_leads": len(today_leads),
        "total_leads": s.exec(select(func.count(Lead.id))).first(),
        "high_leads": s.exec(select(func.count(Lead.id)).where(Lead.intent_level == "高")).first(),
        "groups": s.exec(select(func.count(Group.id))).first(),
        "total_comments": s.exec(select(func.count(Comment.id))).first(),
        "dm_sent": s.exec(select(func.count(DMLog.id)).where(DMLog.status == "成功")).first(),
        "level_dist": _level_dist(s),
    }


def _level_dist(s: Session) -> dict:
    out = {"高": 0, "中": 0, "低": 0, "否": 0}
    for ld in s.exec(select(Lead)).all():
        out[ld.intent_level] = out.get(ld.intent_level, 0) + 1
    return out


@router.get("/logs")
def recent_logs(limit: int = 80, s: Session = Depends(get_session)):
    rows = s.exec(select(RunLog).order_by(RunLog.created_at.desc()).limit(limit)).all()
    return [{"level": r.level, "message": r.message,
             "time": r.created_at.strftime("%H:%M:%S")} for r in reversed(rows)]


@router.get("/stream")
async def stream():
    """SSE：实时推送运行日志。"""
    q = bus.subscribe()

    async def gen():
        try:
            while True:
                msg = await q.get()
                yield {"event": "log", "data": msg}
        finally:
            bus.unsubscribe(q)

    return EventSourceResponse(gen())
