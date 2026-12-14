"""广播（群发）引擎：后台异步按计划批量发送真实私信。

要点：
- 后台任务执行，不阻塞 HTTP 请求；
- 每步短事务操作 SQLite，不跨 sleep 持有 Session；
- 支持即时暂停（Event 唤醒退出）；
- 接入敏感词拦截/替换与 dm_api 真实发送（模板缺失时启动前直接提示）。
"""
import asyncio
import json
import random
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from app.db import engine
from app.models import BroadcastPlan, BroadcastLog, Lead, Account, DMCard
from app.schemas import log
from app.services import sensitive_words as sw

_running_tasks: dict[int, asyncio.Task] = {}
_pause_events: dict[int, asyncio.Event] = {}


def _render_message(template: str, nickname: str = "") -> str:
    """渲染话术模板，支持 {nickname} 变量。"""
    return template.replace("{nickname}", nickname or "您")


def _get_targets(plan: BroadcastPlan, s: Session) -> list[dict]:
    """根据计划获取发送目标列表（跨渠道统一去重 + 跳过黑名单 + 按护栏跳过缺失数字 uid 目标）。"""
    from app.services import safety_guard
    skip_no_uid = safety_guard.get_guard_config()["skip_missing_uid"]
    targets = []
    if plan.target_type == "线索":
        leads = s.exec(select(Lead).where(
            Lead.status == "待处理").order_by(Lead.intent_score.desc())).all()
        for ld in leads:
            u = str(ld.uid or "").strip()
            su = str(ld.sec_uid or "").strip()
            if safety_guard.already_contacted(uid=u, sec_uid=su):
                continue
            if safety_guard.is_blacklisted_target(uid=u, sec_uid=su):
                continue
            if skip_no_uid and not u.isdigit():
                continue
            targets.append({
                "uid": u,
                "sec_uid": su,
                "nickname": ld.nickname or "",
                "lead_id": ld.id,
            })
    elif plan.target_type == "手动输入":
        try:
            uids = json.loads(plan.target_uids or "[]")
            seen = set()
            for uid in uids:
                u = str(uid).strip()
                if not u or u in seen:
                    continue
                seen.add(u)
                if safety_guard.already_contacted(uid=u, sec_uid=u):
                    continue
                if safety_guard.is_blacklisted_target(uid=u, sec_uid=u):
                    continue
                if skip_no_uid and not u.isdigit():
                    continue
                targets.append({"uid": u, "sec_uid": "", "nickname": u, "lead_id": None})
        except Exception:
            pass
    return targets


async def start_plan(plan_id: int) -> dict:
    """校验安全护栏、全局外发单飞互斥锁与模板后后台启动广播计划，立即返回。"""
    from app.services import safety_guard
    if plan_id in _running_tasks and not _running_tasks[plan_id].done():
        return {"ok": False, "busy": True, "error": "计划正在发送中"}

    if safety_guard.get_outbound_owner() is not None:
        return {"ok": False, "busy": True,
                "error": f"已有外发任务运行中（{safety_guard.get_outbound_owner()}），同一时刻仅允许 1 个批量外发任务"}

    if safety_guard.is_assist_only():
        return {
            "ok": False, "assist_only": True,
            "error": "当前已开启「AI 辅助 + 人工触达」保护模式，已阻止全自动群发；如需启用请先在系统设置关闭该模式",
        }

    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        return {
            "ok": False, "cooldown_active": True,
            "error": f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不启动群发",
        }

    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        return {"ok": False, "outside_active_hours": True, "error": hours_msg}

    allowed, quota_msg = safety_guard.check_dm_quotas()
    if not allowed:
        return {"ok": False, "quota_exceeded": True, "error": quota_msg}

    iv_ok, wait_sec = safety_guard.check_dm_interval()
    if not iv_ok:
        return {"ok": False, "rate_limited": True,
                "error": f"距离上次成功发信不足最小间隔，请等待 {wait_sec} 秒后再启动群发"}

    # 预检私信模板是否就绪
    try:
        from app.services import dm_api
        dm_api.load_dm_templates()
    except Exception as e:
        return {"ok": False, "error": str(e)}

    owner = f"broadcast:{plan_id}"
    got_lock, lock_msg = safety_guard.try_acquire_outbound(owner)
    if not got_lock:
        return {"ok": False, "busy": True, "error": lock_msg}

    launched = False
    try:
        with Session(engine) as s:
            plan = s.get(BroadcastPlan, plan_id)
            if not plan:
                return {"ok": False, "error": "计划不存在"}
            if plan.status == "已完成":
                return {"ok": False, "error": "计划已完成"}
            targets = _get_targets(plan, s)
            if not targets:
                return {"ok": False, "error": "没有可发送的目标（均已触达、在黑名单或缺少数字 UID）"}

            plan.status = "发送中"
            plan.last_run_at = datetime.now(timezone.utc)
            s.add(plan); s.commit()

        ev = asyncio.Event()
        _pause_events[plan_id] = ev
        task = asyncio.create_task(_run_plan(plan_id, ev, owner))
        _running_tasks[plan_id] = task
        launched = True
        log(f"【广播】计划 #{plan_id} 已后台启动：待发 {len(targets)} 个目标", "info")
        return {"ok": True, "status": "发送中", "targets": len(targets)}
    finally:
        if not launched:
            safety_guard.release_outbound(owner)


async def _send_target(target: dict, msg: str) -> tuple[bool, str]:
    from app.services import dm_api, safety_guard
    uid_str = target.get("uid", "").strip()
    uid = int(uid_str) if uid_str.isdigit() else None
    if uid is None:
        if safety_guard.get_guard_config()["skip_missing_uid"]:
            return False, "缺少已采集数字 uid，已按护栏跳过高风险 /profile/other 解析"
        sec_uid = target.get("sec_uid", "").strip()
        if not sec_uid:
            return False, "目标缺少有效数字 uid 与 sec_uid"
        try:
            uid, _ = await asyncio.to_thread(dm_api.resolve_uid, sec_uid)
        except Exception as e:
            return False, f"解析 uid 失败: {e}"
    return await asyncio.to_thread(dm_api.send_message, uid, msg)


async def _run_plan(plan_id: int, pause_event: asyncio.Event, owner: str = "") -> None:
    """后台发送循环（短事务 + 逐条安全护栏复核 + 可即时暂停）。"""
    from app.services import safety_guard
    plan_name = f"#{plan_id}"
    sent = success = fail = consecutive_fails = 0
    paused = False
    targets: list[dict] = []
    try:
        with Session(engine) as s:
            plan = s.get(BroadcastPlan, plan_id)
            if not plan:
                return
            plan_name = plan.name
            msg_template = plan.message_template
            card_suffix = ""
            if plan.card_id:
                card = s.get(DMCard, plan.card_id)
                if card:
                    parts = [f"【{card.title}】" if card.title else "", card.desc or "", card.link_url or ""]
                    card_suffix = " ".join(p for p in parts if p).strip()
            daily_limit = max(1, int(plan.daily_limit or 100))
            min_iv_floor = safety_guard.get_guard_config()["min_dm_interval_sec"]
            iv_min = max(1, min_iv_floor, int(plan.interval_min or 60))
            iv_max = max(iv_min, int(plan.interval_max or 90))
            targets = _get_targets(plan, s)
            try:
                acc_ids = json.loads(plan.account_ids or "[]")
            except Exception:
                acc_ids = []
            accounts = [
                {"id": a.id, "nickname": a.nickname or a.uid}
                for a in (s.exec(select(Account).where(
                    Account.id.in_(acc_ids), Account.status == "正常")).all() if acc_ids else [])
            ]

        max_consec = safety_guard.get_guard_config()["max_consecutive_fails"]
        for i, target in enumerate(targets):
            if pause_event.is_set():
                paused = True
                break
            if sent >= daily_limit:
                log(f"【广播】计划「{plan_name}」达到计划每日上限 {daily_limit}，停止本轮", "warn")
                break
            if safety_guard.is_assist_only():
                log("【广播·护栏】运行中途已开启「AI 辅助 + 人工触达」模式，自动暂停计划", "warn")
                paused = True
                break
            if safety_guard.get_cooldown_status()["active"]:
                log("【广播·护栏】检测到熔断冷却保护期已激活，自动暂停计划", "warn")
                paused = True
                break
            in_hours, hours_msg = safety_guard.check_active_hours()
            if not in_hours:
                log(f"【广播·护栏】{hours_msg}，已自动暂停计划", "warn")
                paused = True
                break
            ok_quota, q_msg = safety_guard.check_dm_quotas()
            if not ok_quota:
                log(f"【广播·护栏】{q_msg}，已自动暂停计划", "warn")
                paused = True
                break
            if safety_guard.already_contacted(target.get("uid", ""), target.get("sec_uid", "")) or \
               safety_guard.is_blacklisted_target(target.get("uid", ""), target.get("sec_uid", "")):
                fail += 1
                continue

            raw_msg = _render_message(msg_template, target.get("nickname", ""))
            if card_suffix:
                raw_msg = f"{raw_msg}\n{card_suffix}".strip()
            clean_msg, blocked = sw.sanitize_message(raw_msg)
            acc = accounts[i % len(accounts)] if accounts else None

            if blocked:
                fail += 1
                with Session(engine) as s:
                    s.add(BroadcastLog(
                        plan_id=plan_id,
                        account_id=acc["id"] if acc else None,
                        account_nickname=acc["nickname"] if acc else "默认",
                        target_uid=target.get("uid") or target.get("sec_uid", ""),
                        target_nickname=target.get("nickname", ""),
                        message=raw_msg[:200], status="跳过", error=blocked,
                    ))
                    s.commit()
                log(f"【广播】跳过 {target.get('nickname') or target.get('uid')}：{blocked}", "warn")
                continue

            try:
                ok, reason = await _send_target(target, clean_msg)
            except Exception as e:
                ok, reason = False, str(e)

            sent += 1
            if ok:
                success += 1
                consecutive_fails = 0
                safety_guard.record_dm_sent()
            else:
                fail += 1
                consecutive_fails += 1

            with Session(engine) as s:
                s.add(BroadcastLog(
                    plan_id=plan_id,
                    account_id=acc["id"] if acc else None,
                    account_nickname=acc["nickname"] if acc else "默认",
                    target_uid=target.get("uid") or target.get("sec_uid", ""),
                    target_nickname=target.get("nickname", ""),
                    message=clean_msg[:200],
                    status="成功" if ok else "失败",
                    error="" if ok else reason[:200],
                    sent_at=datetime.now(timezone.utc) if ok else None,
                ))
                if ok and target.get("lead_id"):
                    ld = s.get(Lead, target["lead_id"])
                    if ld:
                        ld.status = "已私信"
                        ld.dm_sent_at = datetime.now(timezone.utc)
                        s.add(ld)
                p = s.get(BroadcastPlan, plan_id)
                if p:
                    p.total_sent += 1
                    if ok:
                        p.total_success += 1
                    else:
                        p.total_fail += 1
                    s.add(p)
                s.commit()

            if not ok and safety_guard.is_circuit_breaker_enabled() and (
                safety_guard.detect_risk_signal(reason) or consecutive_fails >= max_consec
            ):
                why = reason if safety_guard.detect_risk_signal(reason) else f"连续失败 {consecutive_fails} 次（{reason}）"
                safety_guard.trip_circuit_breaker("广播群发", why)
                paused = True
                break

            if i < len(targets) - 1 and sent < daily_limit:
                delay = random.randint(iv_min, iv_max)
                try:
                    await asyncio.wait_for(pause_event.wait(), timeout=delay)
                    paused = True
                    break
                except asyncio.TimeoutError:
                    pass
    finally:
        _running_tasks.pop(plan_id, None)
        _pause_events.pop(plan_id, None)
        if owner:
            safety_guard.release_outbound(owner)
        with Session(engine) as s:
            p = s.get(BroadcastPlan, plan_id)
            if p:
                if paused or p.status == "已暂停":
                    p.status = "已暂停"
                elif sent + fail >= len(targets):
                    p.status = "已完成"
                else:
                    p.status = "已暂停"
                s.add(p); s.commit()
        log(f"【广播】计划「{plan_name}」结束（{'已暂停' if paused else '完成'}）：发送 {sent}，成功 {success}，失败 {fail}", "info")


def pause_plan(plan_id: int) -> dict:
    """立即暂停广播计划。"""
    ev = _pause_events.get(plan_id)
    if ev:
        ev.set()
    with Session(engine) as s:
        plan = s.get(BroadcastPlan, plan_id)
        if not plan:
            return {"ok": False, "error": "计划不存在"}
        plan.status = "已暂停"
        s.add(plan); s.commit()
        log(f"【广播】计划「{plan.name}」已暂停", "info")
        return {"ok": True}


async def stop_all() -> None:
    """服务退出时暂停所有运行中的广播任务。"""
    for ev in list(_pause_events.values()):
        ev.set()
    tasks = list(_running_tasks.values())
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def get_plan_progress(plan_id: int) -> dict:
    """获取计划进度。"""
    with Session(engine) as s:
        plan = s.get(BroadcastPlan, plan_id)
        if not plan:
            return {"error": "计划不存在"}
        logs = s.exec(
            select(BroadcastLog)
            .where(BroadcastLog.plan_id == plan_id)
            .order_by(BroadcastLog.id.desc())
            .limit(100)
        ).all()
        return {
            "plan_id": plan.id, "name": plan.name, "status": plan.status,
            "total_sent": plan.total_sent, "total_success": plan.total_success,
            "total_fail": plan.total_fail,
            "logs": [{
                "id": lg.id, "target_uid": lg.target_uid,
                "target_nickname": lg.target_nickname,
                "status": lg.status, "error": lg.error,
                "sent_at": lg.sent_at,
            } for lg in logs],
        }
