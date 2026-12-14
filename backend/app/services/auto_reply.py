"""自动回复引擎：消息 → 规则匹配 → 回复。

规则类型：
- 关键词：消息包含任一关键词即命中
- 正则：re.search 匹配
- AI：调 LLM 判断是否应回复 + 生成回复（暂用关键词兜底）
"""
import json
import re
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from app.db import engine
from app.models import AutoReplyRule, DMCard
from app.schemas import log


def _get_rules() -> list[AutoReplyRule]:
    """获取启用的自动回复规则，按优先级降序。"""
    with Session(engine) as s:
        return s.exec(select(AutoReplyRule).where(
            AutoReplyRule.enabled == True).order_by(  # noqa: E712
            AutoReplyRule.priority.desc(), AutoReplyRule.id.asc())).all()


def _match_rule(rule: AutoReplyRule, text: str) -> bool:
    """判断消息是否命中规则。"""
    if not text:
        return False
    try:
        if rule.match_type == "关键词":
            kws = json.loads(rule.keywords or "[]")
            return any(kw in text for kw in kws if kw)
        elif rule.match_type == "正则":
            patterns = json.loads(rule.keywords or "[]")
            return any(re.search(p, text) for p in patterns if p)
    except Exception:
        return False
    return False


def find_reply(text: str) -> Optional[AutoReplyRule]:
    """查找匹配的自动回复规则。"""
    for rule in _get_rules():
        if _match_rule(rule, text):
            return rule
    return None


def _format_card(card: Optional[DMCard]) -> str:
    if not card:
        return ""
    parts = [f"【{card.title}】" if card.title else ""]
    if card.desc:
        parts.append(card.desc)
    if card.link_url:
        parts.append(card.link_url)
    return " ".join(p for p in parts if p).strip()


def generate_reply(text: str, sender_nickname: str = "") -> Optional[str]:
    """生成自动回复内容（支持附带图文卡片内容）。"""
    rule = find_reply(text)
    if not rule:
        return None
    reply = (rule.reply_content or "").replace("{nickname}", sender_nickname or "您好").strip()
    card_text = ""
    with Session(engine) as s:
        if rule.reply_card_id:
            card_text = _format_card(s.get(DMCard, rule.reply_card_id))
        r = s.get(AutoReplyRule, rule.id)
        if r:
            r.hit_count += 1
            r.last_hit_at = datetime.now(timezone.utc)
            s.add(r); s.commit()
    full = "\n".join(p for p in (reply, card_text) if p).strip()
    return full if full else None


def process_incoming_message(message_data: dict) -> Optional[dict]:
    """处理收到的消息：判断是否需要自动回复。

    message_data: {conversation_id, sender_uid, sender_nickname, content, ...}
    返回: {reply_content, rule_name, conversation_id} 或 None
    """
    content = message_data.get("content", "")
    try:
        cdata = json.loads(content)
        text = cdata.get("text", "")
    except Exception:
        text = content
    if not text.strip():
        return None

    reply_content = generate_reply(text, message_data.get("sender_nickname", ""))
    if not reply_content:
        return None

    log(f"【自动回复】规则命中，生成回复：{reply_content[:50]}…", "info")
    return {
        "reply_content": reply_content,
        "conversation_id": message_data.get("conversation_id", ""),
        "rule_name": "",
    }


# ---------------- 消息轮询循环 ----------------
_running = False
_poll_task = None
_stop_event = None


def is_polling() -> bool:
    return _running


def _select_poll_conversations(convs: list[dict], max_convs: int) -> list[dict]:
    """仅拉取有未读消息（或无 unread_count 字段）的会话，并按护栏截断单轮上限，杜绝 50 会话轮询风暴。"""
    candidates = []
    for c in convs:
        if not c.get("conversation_id"):
            continue
        unread = c.get("unread_count")
        if unread is not None:
            try:
                if int(unread) <= 0:
                    continue
            except (TypeError, ValueError):
                pass
        candidates.append(c)
    candidates.sort(key=lambda x: int(x.get("unread_count") or 0), reverse=True)
    return candidates[:max(1, max_convs)]


async def start_message_polling():
    """启动低频消息轮询（仅查未读会话、单轮截断、最长挂机时长/夜间自动停止、连续失败熔断）。"""
    global _running, _poll_task, _stop_event
    import asyncio
    import time
    if _running:
        return
    _running = True
    _stop_event = asyncio.Event()
    started_mono = time.monotonic()
    consecutive_fails = 0
    log("【自动回复】低频消息轮询引擎启动", "info")
    try:
        from app.services import message_service, safety_guard
        while _running and not _stop_event.is_set():
            gcfg = safety_guard.get_guard_config()
            if safety_guard.get_cooldown_status()["active"]:
                log("【自动回复·护栏】处于熔断冷却保护期，轮询自动停止", "warn")
                break
            in_hours, hours_msg = safety_guard.check_active_hours()
            if not in_hours:
                log(f"【自动回复·护栏】{hours_msg}，轮询自动停止", "warn")
                break
            elapsed_min = (time.monotonic() - started_mono) / 60.0
            if elapsed_min >= gcfg["max_monitor_minutes"]:
                log(f"【自动回复·护栏】达到单次最长轮询时长（{gcfg['max_monitor_minutes']} 分钟），自动停止以保护账号", "warn")
                break

            max_consec = gcfg["max_consecutive_fails"]
            try:
                acc = message_service._get_active_account()
                my_uid = str(acc.get("uid") or "").strip() if acc else ""
                convs = await asyncio.to_thread(message_service.fetch_conversations)
                target_convs = _select_poll_conversations(convs, gcfg["max_convs_per_poll"])
                for idx, c in enumerate(target_convs):
                    if not _running or _stop_event.is_set():
                        break
                    conv_id = c.get("conversation_id", "")
                    msgs = await asyncio.to_thread(message_service.fetch_messages, conv_id)
                    new_count = message_service.save_messages(conv_id, msgs)
                    if new_count > 0:
                        for m in msgs[:new_count]:
                            if not _running or _stop_event.is_set():
                                break
                            sender_uid = str(m.get("sender_uid") or "")
                            if my_uid and sender_uid == my_uid:
                                continue  # 跳过自己发出的消息，防止死循环
                            m_with_conv = {**m, "conversation_id": conv_id}
                            result = process_incoming_message(m_with_conv)
                            if result:
                                if safety_guard.is_assist_only():
                                    log(
                                        f"【自动回复·辅助草稿】会话 {conv_id[:20]}… 命中规则（保护模式未自动发送），"
                                        f"建议回复：{result['reply_content'][:80]}",
                                        "info",
                                    )
                                    continue
                                participant = str(c.get("participant_uid") or "").strip()
                                if (not my_uid or not participant or participant != sender_uid
                                        or safety_guard.is_blacklisted_target(participant, c.get("participant_sec_uid", ""))):
                                    log("【自动回复】接收人未确认或已在黑名单，已阻止发送", "warn")
                                    continue
                                res = await asyncio.to_thread(
                                    message_service.send_message,
                                    conv_id, result["reply_content"],
                                    auto_sender_uid=sender_uid,
                                )
                                if res.get("ok"):
                                    consecutive_fails = 0
                                else:
                                    err = str(res.get("error") or "")
                                    log(f"【自动回复】发送失败：{err}", "warn")
                                    if res.get("review_required") or res.get("blocked") or res.get("busy"):
                                        return
                                    if res.get("rate_limited") or res.get("quota_exceeded"):
                                        break
                                    if safety_guard.get_cooldown_status()["active"]:
                                        stop_message_polling()
                                        break
                                    consecutive_fails += 1
                                    if safety_guard.is_circuit_breaker_enabled() and (
                                        safety_guard.detect_risk_signal(err) or consecutive_fails >= max_consec
                                    ):
                                        why = err if safety_guard.detect_risk_signal(err) else f"连续失败 {consecutive_fails} 次（{err}）"
                                        safety_guard.trip_circuit_breaker("自动回复", why)
                                        stop_message_polling()
                                        break
                    if idx < len(target_convs) - 1 and _running and not _stop_event.is_set():
                        polite = safety_guard.random_scrape_delay()
                        if polite > 0:
                            try:
                                await asyncio.wait_for(_stop_event.wait(), timeout=polite)
                                break
                            except asyncio.TimeoutError:
                                pass
            except safety_guard.SafetyStateError as e:
                log(f"【自动回复·护栏】{e}，立即停止轮询", "error")
                break
            except safety_guard.RiskControlTripped as e:
                log(f"【自动回复·护栏】拉取消息命中风控（{e}），立即停止轮询", "error")
                break
            except Exception as e:
                consecutive_fails += 1
                log(f"【自动回复】轮询异常（第 {consecutive_fails} 次）：{e}", "warn")
                if safety_guard.is_circuit_breaker_enabled() and (
                    safety_guard.detect_risk_signal(str(e)) or consecutive_fails >= max_consec
                ):
                    safety_guard.trip_circuit_breaker("自动回复", str(e))
                    break

            if not _running or _stop_event.is_set():
                break
            poll_sec = safety_guard.get_guard_config()["auto_reply_poll_sec"]
            try:
                await asyncio.wait_for(_stop_event.wait(), timeout=poll_sec)
            except asyncio.TimeoutError:
                pass
    finally:
        _running = False
        _poll_task = None
        _stop_event = None


def ensure_polling_started() -> dict:
    """后台启动轮询任务（受熔断冷却与作息时段保护）。"""
    global _poll_task
    import asyncio
    from app.services import safety_guard
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        return {
            "ok": False, "running": False, "started": False, "cooldown_active": True,
            "error": f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不启动自动回复轮询",
        }
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        return {
            "ok": False, "running": False, "started": False, "outside_active_hours": True,
            "error": hours_msg,
        }
    if _running and _poll_task and not _poll_task.done():
        return {"ok": True, "running": True, "started": False}
    _poll_task = asyncio.create_task(start_message_polling())
    return {"ok": True, "running": True, "started": True}


def stop_message_polling():
    """停止消息轮询（即时唤醒退出）。"""
    global _running, _poll_task, _stop_event
    _running = False
    if _stop_event is not None:
        try:
            _stop_event.set()
        except Exception:
            pass
    if _poll_task and not _poll_task.done():
        _poll_task.cancel()
    _poll_task = None
    log("【自动回复】消息轮询引擎停止", "info")
