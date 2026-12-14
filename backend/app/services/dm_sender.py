"""私信发送：API 直连(imapi) + 安全护栏（去重/限频/二次确认/话术随机化/全量日志）。

实现：解析目标 uid → create_conversation → send_msg，直接打 imapi.douyin.com，
绕过 DOM 聊天面板渲染（rmc-nocaptcha 对 DOM 自动化的阻断）。
诚实边界：抖音 IM 接口另有频控/风控，密集自动化会被拒(INVALID_REQUEST/响应解析失败)。
护栏按账号安全保守设置（见 config: DM_MAX_PER_RUN/DM_DELAY_MIN/MAX）。"""
import asyncio
import json
import random
import time
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from app.config import settings, has_deepseek
from app.db import engine
from app.models import Lead, DMLog
from app.schemas import log

# 话术随机化短语
_OPENERS = ["您好", "你好", "哈喽", "嗨"]
_CLOSERS = ["期待回复～", "方便的话回复下哦", "随时联系！", "祝生意兴隆～"]


def render_message(template: str, nickname: str) -> str:
    msg = template.replace("{nickname}", nickname or "您")
    # 轻微随机化：若模板不含固定开头，随机加招呼
    if not any(msg.startswith(o) for o in _OPENERS):
        msg = random.choice(_OPENERS) + "，" + msg
    if random.random() < 0.5:
        msg = msg.rstrip("。.!！?？") + random.choice(_CLOSERS)
    return msg


def _generate_dm_messages(leads: list[Lead]) -> dict:
    """AI 模式：按 dm_gen_prompt 批量为每个线索生成个性化私信。
    返回 {lead_id: 文案}；DeepSeek 未配置/失败/解析失败均返回 {}（调用方回退固定模板）。"""
    from app.services import llm
    with Session(engine) as s:
        prompt_tpl = _get_setting(s, "dm_gen_prompt", settings.default_dm_gen_prompt)
        product = _get_setting(s, "product_name", "")
    if not has_deepseek() or not leads:
        return {}
    items = [{"lead_id": ld.id, "nickname": ld.nickname or "您",
              "comment": (ld.comment_text or "")[:200]} for ld in leads]
    sys_prompt = prompt_tpl.replace("{product}", product)
    user = ("请为以下用户逐条生成私信，严格按指定JSON输出。用户列表：\n"
            + json.dumps(items, ensure_ascii=False))
    content = llm.chat([
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user},
    ], json_mode=True, max_tokens=2000)
    if not content:
        return {}
    data = llm.parse_json_object(content)
    if not data:
        log("【私信】AI 生成结果解析失败，回退固定模板", "warn")
        return {}
    try:
        out = {}
        for m in data.get("messages", []):
            lid, txt = m.get("lead_id"), (m.get("text") or "").strip()
            if lid is not None and txt:
                out[int(lid)] = txt
        return out
    except Exception:
        log("【私信】AI 生成结果解析失败，回退固定模板", "warn")
        return {}


def _already_sent(sec_uid: str, uid: str = "") -> bool:
    from app.services import safety_guard
    return safety_guard.already_contacted(uid=uid, sec_uid=sec_uid)


async def _send_one(lead: Lead, message: str) -> tuple[bool, str]:
    """API 直连私信：建会话 → 发送。返回(成功, 原因)。
    优先用采集时已拿到的数字 lead.uid（跳过风控的 www /profile/other 解析）；
    若开启 safety_skip_missing_uid（默认开启），缺少数字 uid 时直接跳过高风险解析。"""
    from app.services import dm_api, safety_guard, sensitive_words as sw
    clean_msg, blocked = sw.sanitize_message(message)
    if blocked:
        return False, f"敏感词拦截: {blocked}"

    uid = None
    if str(getattr(lead, "uid", "") or "").isdigit():
        uid = int(lead.uid)
        log(f"【私信·API】命中已采集 uid={uid} sec_uid={lead.sec_uid[:16]}…（跳过 www 解析）", "info")
    else:
        if safety_guard.get_guard_config()["skip_missing_uid"]:
            return False, "缺少已采集数字 uid，已按护栏跳过高风险 /profile/other 解析（建议人工触达）"
        log(f"【私信·API】lead 无 uid，回退 www 解析 sec_uid={lead.sec_uid[:16]}…", "info")
        try:
            uid, _nick = await asyncio.to_thread(dm_api.resolve_uid, lead.sec_uid)
        except Exception as e:
            return False, f"解析uid失败: {e}"
    log(f"【私信·API】uid={uid} → 发送", "info")
    ok, reason = await asyncio.to_thread(dm_api.send_message, uid, clean_msg)
    return ok, reason


async def send_dm(lead_ids: list[int], template: Optional[str] = None,
                  confirm: bool = False, messages: Optional[dict] = None) -> dict:
    """对线索批量发送私信（单飞互斥、人工辅助模式、作息保护、全局双层硬上限、跨渠道去重与遇风控熔断）。"""
    from app.services import safety_guard
    with Session(engine) as s:
        leads = s.exec(select(Lead).where(Lead.id.in_(lead_ids))).all()
        tmpl = template or _get_setting(s, "dm_template", settings.default_dm_template)
        dm_mode = _get_setting(s, "dm_mode", settings.default_dm_mode)
        if not confirm:
            log("【私信】未确认，已阻止发送（需前端二次确认）", "warn")
            return {"skipped": len(leads), "reason": "需二次确认"}

    # 护栏 0：全局外发单飞锁（禁止私信与群发/多批次并发发送）
    owner = "dm_sender"
    got_lock, lock_msg = safety_guard.try_acquire_outbound(owner)
    if not got_lock:
        log(f"【私信·护栏】{lock_msg}", "warn")
        return {"success": 0, "fail": 0, "skipped": len(leads), "total": len(leads),
                "busy": True, "reason": lock_msg}

    try:
        return await _send_dm_impl(leads, tmpl, dm_mode, messages)
    finally:
        safety_guard.release_outbound(owner)


async def _send_dm_impl(leads: list[Lead], tmpl: str, dm_mode: str,
                        messages: Optional[dict]) -> dict:
    from app.services import safety_guard

    # 护栏 1：AI 辅助 + 人工触达模式默认阻止全自动真发
    if safety_guard.is_assist_only():
        reason = "当前已开启「AI 辅助 + 人工触达」保护模式：请在预览弹窗复制话术人工发送，或在系统设置中关闭该模式"
        log(f"【私信·护栏】{reason}", "warn")
        return {"success": 0, "fail": 0, "skipped": len(leads), "total": len(leads),
                "assist_only": True, "reason": reason}

    # 护栏 1.5：熔断冷却保护期拦截
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        reason = f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟，原因：{cd['reason']}），暂不发送私信"
        log(f"【私信·护栏】{reason}", "warn")
        return {"success": 0, "fail": 0, "skipped": len(leads), "total": len(leads),
                "cooldown_active": True, "reason": reason}

    # 护栏 1.8：作息时段保护
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        log(f"【私信·护栏】{hours_msg}", "warn")
        return {"success": 0, "fail": 0, "skipped": len(leads), "total": len(leads),
                "outside_active_hours": True, "reason": hours_msg}

    # 护栏 2：全局单日 + 每小时私信硬上限 + 跨批次最小发送间隔
    allowed, quota_msg = safety_guard.check_dm_quotas()
    if not allowed:
        log(f"【私信·护栏】{quota_msg}", "warn")
        return {"success": 0, "fail": 0, "skipped": len(leads), "total": len(leads),
                "quota_exceeded": True, "reason": quota_msg}
    iv_ok, wait_sec = safety_guard.check_dm_interval()
    if not iv_ok:
        reason = f"距离上次成功发信不足最小间隔，请等待 {wait_sec} 秒后再发（防止拆单高频绕过护栏）"
        log(f"【私信·护栏】{reason}", "warn")
        return {"success": 0, "fail": 0, "skipped": len(leads), "total": len(leads),
                "rate_limited": True, "reason": reason}
    _, d_used, d_cap = safety_guard.check_daily_dm_quota()
    _, h_used, h_cap = safety_guard.check_hourly_dm_quota()
    gcfg = safety_guard.get_guard_config()

    # 前端回传的文案（JSON 键为字符串，统一转 int）
    msgs = {}
    if messages:
        try:
            msgs = {int(k): v for k, v in messages.items()}
        except Exception:
            msgs = {}

    # 模板预检：create/send 模板缺失或过期则整体跳过，给出明确指引（不进入发送循环）
    try:
        from app.services import dm_api
        dm_api.load_dm_templates()
    except Exception as e:
        log(f"【私信】模板不可用：{e}", "error")
        return {"success": 0, "fail": 0, "skipped": len(leads),
                "total": len(leads), "reason": str(e)}

    # 跨渠道去重 + 黑名单 + 缺数字 UID 跳过 + 限频截断
    skip_no_uid = gcfg["skip_missing_uid"]
    todo, skipped = [], []
    for ld in leads:
        if _already_sent(ld.sec_uid, ld.uid):
            skipped.append((ld, "已在任意渠道发送过，跨渠道去重跳过")); continue
        if ld.status == "黑名单" or safety_guard.is_blacklisted_target(ld.uid, ld.sec_uid):
            skipped.append((ld, "黑名单")); continue
        if skip_no_uid and not str(getattr(ld, "uid", "") or "").isdigit():
            skipped.append((ld, "缺少已采集数字 uid，跳过高风险 /profile/other 解析")); continue
        todo.append(ld)
    remain = min(max(0, d_cap - d_used), max(0, h_cap - h_used))
    todo = todo[: min(settings.dm_max_per_run, remain)]

    log(f"【私信】准备真发：待发 {len(todo)}，跳过 {len(skipped)}（日配额 {d_used}/{d_cap}，时配额 {h_used}/{h_cap}）", "info")
    ai_msgs = {}
    if dm_mode == "AI生成" and not msgs:
        ai_msgs = _generate_dm_messages(todo)
    success, fail, consecutive_fails = 0, 0, 0
    circuit_broken = False
    stop_reason = ""
    max_consec = gcfg["max_consecutive_fails"]
    delay_min = max(settings.dm_delay_min, gcfg["min_dm_interval_sec"])
    delay_max = max(delay_min, settings.dm_delay_max)

    for i, ld in enumerate(todo):
        # 逐条发送前完整复核：辅助模式 / 冷却期 / 作息时段 / 双层硬配额 / 跨渠道去重
        if safety_guard.is_assist_only():
            stop_reason = "运行中途检测到已切换为「AI 辅助 + 人工触达」模式，立即停止剩余发送"
            log(f"【私信·护栏】{stop_reason}", "warn")
            break
        cd_now = safety_guard.get_cooldown_status()
        if cd_now["active"]:
            stop_reason = f"运行中途触发熔断冷却保护期（剩余约 {cd_now['remaining_minutes']} 分钟），停止剩余发送"
            log(f"【私信·护栏】{stop_reason}", "warn")
            circuit_broken = True
            break
        in_h, h_msg = safety_guard.check_active_hours()
        if not in_h:
            stop_reason = h_msg
            log(f"【私信·护栏】{stop_reason}", "warn")
            break
        ok_quota, q_msg = safety_guard.check_dm_quotas()
        if not ok_quota:
            stop_reason = q_msg
            log(f"【私信·护栏】{stop_reason}", "warn")
            break
        if _already_sent(ld.sec_uid, ld.uid):
            skipped.append((ld, "跨渠道去重跳过"))
            continue

        if ld.id in msgs:
            msg = msgs[ld.id]
        elif ld.id in ai_msgs:
            msg = ai_msgs[ld.id]
        else:
            msg = render_message(tmpl, ld.nickname)
        try:
            ok, err = await _send_one(ld, msg)
            if ok:
                _record(ld, msg, status="成功")
                _mark_lead_sent(ld.id)
                safety_guard.record_dm_sent()
                success += 1
                consecutive_fails = 0
                log(f"【私信】✓ 已发送 → {ld.nickname}", "info")
            else:
                _record(ld, msg, status="失败", error=err)
                fail += 1
                consecutive_fails += 1
                log(f"【私信】✗ 失败 → {ld.nickname}：{err}", "warn")
                if safety_guard.is_circuit_breaker_enabled() and (
                    safety_guard.detect_risk_signal(err) or consecutive_fails >= max_consec
                ):
                    why = err if safety_guard.detect_risk_signal(err) else f"连续失败 {consecutive_fails} 次（{err}）"
                    stop_reason = safety_guard.trip_circuit_breaker("私信触达", why)
                    circuit_broken = True
                    break
        except Exception as e:
            err_s = str(e)
            _record(ld, msg, status="失败", error=err_s)
            fail += 1
            consecutive_fails += 1
            if safety_guard.is_circuit_breaker_enabled() and (
                safety_guard.detect_risk_signal(err_s) or consecutive_fails >= max_consec
            ):
                why = err_s if safety_guard.detect_risk_signal(err_s) else f"连续失败 {consecutive_fails} 次（{err_s}）"
                stop_reason = safety_guard.trip_circuit_breaker("私信触达", why)
                circuit_broken = True
                break
        # 限频延迟（受最小发送间隔硬底线约束）
        if i < len(todo) - 1:
            delay = random.randint(delay_min, delay_max)
            if delay > 0:
                log(f"【私信】等待 {delay}s 后发送下一条…", "info")
                await asyncio.sleep(delay)

    log(f"【私信】完成：成功 {success}，失败 {fail}，跳过 {len(skipped)}", "info")
    return {"success": success, "fail": fail, "skipped": len(skipped), "total": len(leads),
            "circuit_broken": circuit_broken, "reason": stop_reason}


def _record(ld: Lead, message: str, status: str, error: str = "") -> None:
    with Session(engine) as s:
        s.add(DMLog(lead_id=ld.id, sec_uid=ld.sec_uid, nickname=ld.nickname,
                    message=message, status=status, error=error, dry_run=False))
        s.commit()


def _mark_lead_sent(lead_id: int) -> None:
    with Session(engine) as s:
        ld = s.get(Lead, lead_id)
        if ld:
            ld.status = "已私信"; ld.dm_sent_at = datetime.now(timezone.utc)
            s.add(ld); s.commit()


def _get_setting(s: Session, key: str, default: str) -> str:
    from app.models import SystemSetting
    row = s.exec(select(SystemSetting).where(SystemSetting.key == key)).first()
    return row.value if row else default


def preview_dm(lead_ids: list[int], template: Optional[str] = None) -> list[dict]:
    with Session(engine) as s:
        leads = s.exec(select(Lead).where(Lead.id.in_(lead_ids))).all()
        tmpl = template or _get_setting(s, "dm_template", settings.default_dm_template)
        dm_mode = _get_setting(s, "dm_mode", settings.default_dm_mode)
    # AI 生成模式：批量生成个性化文案；失败回退固定模板
    ai_msgs = {}
    if dm_mode == "AI生成":
        ai_msgs = _generate_dm_messages(leads)
        if ai_msgs:
            log(f"【私信】AI 已生成 {len(ai_msgs)} 条个性化文案", "info")
        else:
            log("【私信】AI 生成失败，本次回退固定模板", "warn")
    out = []
    for ld in leads:
        if ld.id in ai_msgs:
            msg, generated = ai_msgs[ld.id], True
        else:
            msg, generated = render_message(tmpl, ld.nickname), False
        out.append({
            "lead_id": ld.id, "nickname": ld.nickname, "sec_uid": ld.sec_uid,
            "message": msg, "generated": generated,
            "missing_uid": not str(getattr(ld, "uid", "") or "").isdigit(),
            "will_skip": _already_sent(ld.sec_uid, ld.uid) or ld.status == "黑名单",
        })
    return out
