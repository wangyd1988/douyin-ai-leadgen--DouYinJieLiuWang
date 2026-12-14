"""数据看板：统计卡片 + SSE 实时日志。"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends
from sqlmodel import Session, select, func
from sse_starlette.sse import EventSourceResponse

from app.db import get_session
from app.models import Video, Comment, Lead, Group, RunLog, DMLog
from app.schemas import bus

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/stats")
def stats(s: Session = Depends(get_session)):
    # 按本地零点转换为 UTC，避免东八区偏移 8 小时
    local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    today_utc = local_midnight.astimezone(timezone.utc)
    today_leads = s.exec(
        select(func.count(Lead.id)).where(Lead.collected_at >= today_utc)
    ).first() or 0
    from app.services import safety_guard
    summary = safety_guard.get_safety_summary()
    return {
        "pending_videos": s.exec(select(func.count(Video.id)).where(Video.status == "待筛选")).first() or 0,
        "monitoring_videos": s.exec(select(func.count(Video.id)).where(Video.status == "监控中")).first() or 0,
        "today_leads": today_leads,
        "total_leads": s.exec(select(func.count(Lead.id))).first() or 0,
        "high_leads": s.exec(select(func.count(Lead.id)).where(Lead.intent_level == "高")).first() or 0,
        "groups": s.exec(select(func.count(Group.id))).first() or 0,
        "total_comments": s.exec(select(func.count(Comment.id))).first() or 0,
        "dm_sent": s.exec(select(func.count(DMLog.id)).where(DMLog.status == "成功")).first() or 0,
        "daily_dm_used": summary["daily_dm_used"],
        "daily_dm_cap": summary["daily_dm_cap"],
        "hourly_dm_used": summary["hourly_dm_used"],
        "hourly_dm_cap": summary["hourly_dm_cap"],
        "daily_scrape_used": summary["daily_scrape_used"],
        "daily_scrape_cap": summary["daily_scrape_cap"],
        "assist_only": summary["assist_only"],
        "in_active_hours": summary["in_active_hours"],
        "cooldown": summary["cooldown"],
        "level_dist": _level_dist(s),
    }


def _level_dist(s: Session) -> dict:
    out = {"高": 0, "中": 0, "低": 0, "否": 0}
    rows = s.exec(select(Lead.intent_level, func.count(Lead.id)).group_by(Lead.intent_level)).all()
    for lvl, cnt in rows:
        out[lvl] = cnt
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
