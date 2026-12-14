"""数据看板：统计卡片 + SSE 实时日志。"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case
from sqlmodel import Session, select, func
from sse_starlette.sse import EventSourceResponse

from app.db import get_session
from app.models import Video, Comment, Lead, Group, RunLog, DMLog
from app.schemas import bus

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


def _count(s: Session, model, *conds) -> int:
    stmt = select(func.count(model.id))
    for c in conds:
        stmt = stmt.where(c)
    return int(s.exec(stmt).first() or 0)


@router.get("/stats")
def stats(s: Session = Depends(get_session)):
    # 按本地零点转换为 UTC，避免东八区偏移 8 小时
    local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    today_utc = local_midnight.astimezone(timezone.utc)

    # 同表多计数合并为一条条件聚合查询（此前每张卡片各查一次）
    video_row = s.exec(
        select(
            func.coalesce(func.sum(case((Video.status == "待筛选", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Video.status == "监控中", 1), else_=0)), 0),
        )
    ).first()
    lead_row = s.exec(
        select(
            func.count(Lead.id),
            func.coalesce(func.sum(case((Lead.collected_at >= today_utc, 1), else_=0)), 0),
            func.coalesce(func.sum(case((Lead.intent_level == "高", 1), else_=0)), 0),
        )
    ).first()

    from app.services import safety_guard
    summary = safety_guard.get_safety_summary()
    return {
        "pending_videos": int(video_row[0] or 0) if video_row else 0,
        "monitoring_videos": int(video_row[1] or 0) if video_row else 0,
        "today_leads": int(lead_row[1] or 0) if lead_row else 0,
        "total_leads": int(lead_row[0] or 0) if lead_row else 0,
        "high_leads": int(lead_row[2] or 0) if lead_row else 0,
        "groups": _count(s, Group),
        "total_comments": _count(s, Comment),
        "dm_sent": _count(s, DMLog, DMLog.status == "成功"),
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
def recent_logs(limit: int = Query(default=80, ge=1, le=500),
                s: Session = Depends(get_session)):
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
