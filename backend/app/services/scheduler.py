"""定时调度：每日采集/挖评论/AI打分 + 智能计划循环（DEMO 简化）。"""
import asyncio
from typing import Optional
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import settings
from app.schemas import log
from app.db import engine
from app.models import Video, SmartPlan, Group, SystemSetting
from sqlmodel import Session, select
import json

_scheduler: Optional[AsyncIOScheduler] = None


async def daily_run() -> None:
    """每日：对监控中视频挖新评论 + AI 打分；按智能计划补充作品。"""
    log("【调度】每日任务启动", "info")
    from app.services import pipeline, intent_ai
    with Session(engine) as s:
        videos = s.exec(select(Video).where(Video.status == "监控中")).all()
    for v in videos[:20]:
        try:
            await pipeline.mine_video(v.id)
        except Exception as e:
            log(f"【调度】挖评论失败 video={v.id}: {e}", "warn")

    # 智能计划：作品数低于阈值则补充
    with Session(engine) as s:
        plans = s.exec(select(SmartPlan).where(SmartPlan.enabled)).all()
        for p in plans:
            replenish = json.loads(p.replenish_rules or "{}")
            threshold = int(replenish.get("threshold", 50))
            count = s.exec(select(Video).where(Video.status == "监控中", Video.group_id == p.group_id)).all()
            if len(count) < threshold:
                src = json.loads(p.source_config or "{}")
                kws = src.get("keywords", [])
                if kws:
                    await pipeline.collect_keyword(kws, per_count=10, group_id=p.group_id)
                    log(f"【调度】智能计划「{p.name}」补充作品", "info")
    log("【调度】每日任务完成", "info")


def start_scheduler() -> None:
    global _scheduler
    if _scheduler:
        return
    _scheduler = AsyncIOScheduler()
    # 每天 10:07 跑一次（避开整点）
    _scheduler.add_job(daily_run, "cron", hour=10, minute=7, id="daily")
    _scheduler.start()
    log("【调度】已启动定时任务（每日 10:07）", "info")


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False); _scheduler = None
