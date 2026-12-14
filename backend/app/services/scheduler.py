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
    """每日：对监控中视频挖新评论 + AI 打分；按智能计划补充作品（受冷却期、礼貌间隔与日上限保护）。"""
    from app.services import pipeline, safety_guard
    from app.db import prune_old_logs
    try:
        prune_old_logs()
    except Exception:
        pass
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        log(f"【调度·护栏】当前处于熔断冷却期（剩余约 {cd['remaining_minutes']} 分钟），跳过本次定时任务", "warn")
        return
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        log(f"【调度·护栏】{hours_msg}，跳过本次定时任务", "warn")
        return
    log("【调度】每日任务启动", "info")
    with Session(engine) as s:
        videos = s.exec(select(Video).where(Video.status == "监控中")).all()
    batch = videos[:20]
    for idx, v in enumerate(batch):
        if not safety_guard.check_active_hours()[0]:
            log("【调度·护栏】进入非作息时段，终止本次定时任务", "warn")
            return
        try:
            r = await pipeline.mine_video(v.id)
            if r.get("circuit_broken"):
                log("【调度·护栏】触发风控熔断，终止本次定时任务", "warn")
                return
        except Exception as e:
            log(f"【调度】挖评论失败 video={v.id}: {e}", "warn")
        if idx < len(batch) - 1:
            delay = safety_guard.random_scrape_delay()
            if delay > 0:
                await asyncio.sleep(delay)

    # 智能计划：作品数低于阈值且未触达日采集上限则补充
    with Session(engine) as s:
        plans = s.exec(select(SmartPlan).where(SmartPlan.enabled)).all()
        plan_specs = []
        for p in plans:
            replenish = json.loads(p.replenish_rules or "{}")
            threshold = int(replenish.get("threshold", 50))
            count = s.exec(select(Video).where(Video.status == "监控中", Video.group_id == p.group_id)).all()
            if len(count) < threshold:
                src = json.loads(p.source_config or "{}")
                kws = src.get("keywords", [])
                if kws:
                    plan_specs.append((p.name, kws, p.group_id))
    for name, kws, gid in plan_specs:
        if safety_guard.get_cooldown_status()["active"] or not safety_guard.check_active_hours()[0]:
            log("【调度·护栏】进入冷却期或非作息时段，停止后续智能计划补充", "warn")
            break
        ok_q, _, _ = safety_guard.check_daily_scrape_quota()
        if not ok_q:
            log("【调度·护栏】已达每日采集上限，停止后续智能计划补充", "warn")
            break
        r = await pipeline.collect_keyword(kws, per_count=10, group_id=gid)
        log(f"【调度】智能计划「{name}」补充作品", "info")
        if r.get("circuit_broken"):
            break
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
