"""消息管理：拉取会话列表/消息 + 发送（文本/卡片）。"""
import json
from typing import Optional

import requests
from sqlmodel import Session, select

from app.db import engine
from app.models import Conversation, Message, Account, DMLog

requests.packages.urllib3.disable_warnings()
_consec_send_fails = 0


def _check_im_response_risk(data: dict, module: str) -> None:
    """检测抖音 IM 接口返回中的风控/频控信号，命中即触发熔断并抛出 RiskControlTripped。"""
    if not isinstance(data, dict):
        return
    sc = data.get("status_code")
    msg = str(data.get("status_msg") or "")
    if sc in (None, 0):
        return
    from app.services import safety_guard
    signal = f"status_code={sc} {msg}".strip()
    if safety_guard.is_circuit_breaker_enabled() and (
        sc == 2483 or safety_guard.detect_risk_signal(signal)
    ):
        safety_guard.trip_circuit_breaker(module, signal)
        raise safety_guard.RiskControlTripped(signal)


def _get_active_account() -> Optional[dict]:
    """获取当前激活的账号（含 cookies）。"""
    with Session(engine) as s:
        from app.models import SystemSetting
        row = s.exec(select(SystemSetting).where(SystemSetting.key == "current_account_id")).first()
        if row:
            acc = s.get(Account, int(row.value))
            if acc:
                try:
                    cookies = {c["name"]: c["value"] for c in json.loads(acc.cookies)}
                    return {"account_id": acc.id, "cookies": cookies,
                            "nickname": acc.nickname, "uid": acc.uid}
                except Exception:
                    pass
    return None


def fetch_conversations() -> list[dict]:
    """拉取 imapi 会话列表（需要有效的登录态 cookie）。"""
    acc = _get_active_account()
    if not acc:
        return []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
    }
    params = {
        "aid": "6383",
        "device_platform": "web",
        "cursor": "0",
        "count": "50",
        "inbox_type": "ALL",
    }
    try:
        from app.services import proxy_pool, safety_guard
        r = requests.get("https://www.douyin.com/aweme/v1/web/im/conversation/list/",
                         headers=headers, cookies=acc["cookies"], params=params,
                         proxies=proxy_pool.get_requests_proxies(), timeout=10, verify=False)
        data = r.json()
        _check_im_response_risk(data, "会话拉取")
        convs = data.get("data", {}).get("conversation_list", [])
        return [
            {
                "conversation_id": c.get("conversation_id", ""),
                "conversation_short_id": c.get("conversation_short_id", 0),
                "participant_uid": c.get("participant", {}).get("uid", ""),
                "participant_nickname": c.get("participant", {}).get("nickname", ""),
                "last_message": (c.get("last_message", {}) or {}).get("content", "")[:100],
                "unread_count": c.get("unread_count", 0),
            }
            for c in convs
        ]
    except (safety_guard.RiskControlTripped, safety_guard.SafetyStateError):
        raise
    except Exception:
        return []


def fetch_messages(conversation_id: str, cursor: str = "0", count: int = 50) -> list[dict]:
    """拉取指定会话的消息列表。"""
    acc = _get_active_account()
    if not acc:
        return []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
    }
    params = {
        "aid": "6383",
        "device_platform": "web",
        "conversation_id": conversation_id,
        "cursor": cursor,
        "count": str(count),
    }
    try:
        from app.services import proxy_pool, safety_guard
        r = requests.get("https://www.douyin.com/aweme/v1/web/im/message/list/",
                         headers=headers, cookies=acc["cookies"], params=params,
                         proxies=proxy_pool.get_requests_proxies(), timeout=10, verify=False)
        data = r.json()
        _check_im_response_risk(data, "消息拉取")
        msgs = data.get("data", {}).get("message_list", [])
        return [
            {
                "server_msg_id": m.get("server_message_id", 0),
                "client_msg_id": m.get("client_message_id", ""),
                "message_type": m.get("message_type", 0),
                "content": m.get("content", ""),
                "sender_uid": m.get("sender", {}).get("uid", ""),
                "sender_nickname": m.get("sender", {}).get("nickname", ""),
                "send_time": m.get("send_time", 0),
            }
            for m in msgs
        ]
    except (safety_guard.RiskControlTripped, safety_guard.SafetyStateError):
        raise
    except Exception:
        return []


def save_conversations(convs: list[dict]) -> int:
    """保存/更新会话列表到本地（缓存）。"""
    count = 0
    with Session(engine) as s:
        acc = _get_active_account()
        account_id = acc["account_id"] if acc else None
        for c in convs:
            row = s.exec(select(Conversation).where(
                Conversation.conversation_id == c["conversation_id"])).first()
            if not row:
                row = Conversation(conversation_id=c["conversation_id"])
                count += 1
            row.conversation_short_id = c.get("conversation_short_id", 0)
            row.participant_uid = c.get("participant_uid", "")
            row.participant_nickname = c.get("participant_nickname", "")
            row.last_message = c.get("last_message", "")
            row.unread_count = c.get("unread_count", 0)
            row.account_id = account_id
            s.add(row)
        s.commit()
    return count


def save_messages(conversation_id: str, msgs: list[dict]) -> int:
    """保存/更新消息到本地（缓存）。"""
    count = 0
    with Session(engine) as s:
        for m in msgs:
            exist = s.exec(select(Message).where(
                Message.server_msg_id == m["server_msg_id"],
                Message.conversation_id == conversation_id)).first()
            if exist:
                continue
            content = m.get("content", "")
            parsed = content
            try:
                cdata = json.loads(content)
                parsed = cdata.get("text", content)
            except Exception:
                pass
            s.add(Message(
                conversation_id=conversation_id,
                server_msg_id=m["server_msg_id"],
                client_msg_id=m.get("client_msg_id", ""),
                message_type=m.get("message_type", 0),
                content=content,
                content_parsed=parsed,
                sender_uid=m.get("sender_uid", ""),
                sender_nickname=m.get("sender_nickname", ""),
                send_time=m.get("send_time", 0),
            ))
            count += 1
        s.commit()
    return count


def sync_all() -> dict:
    """同步所有会话列表（受熔断冷却、作息时段与风控熔断保护）。"""
    from app.services import safety_guard
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        return {"ok": False, "cooldown_active": True, "conversations": 0, "new": 0,
                "error": f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不同步会话"}
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        return {"ok": False, "outside_active_hours": True, "conversations": 0, "new": 0, "error": hours_msg}
    try:
        convs = fetch_conversations()
    except safety_guard.RiskControlTripped as e:
        return {"ok": False, "circuit_broken": True, "conversations": 0, "new": 0, "error": str(e)}
    new_convs = save_conversations(convs)
    return {"ok": True, "conversations": len(convs), "new": new_convs}


def send_message(conversation_id: str, content: str, message_type: str = "text",
                 *, auto_sender_uid: Optional[str] = None) -> dict:
    from app.services import safety_guard
    token, reason = safety_guard.try_acquire_outbound("message")
    if token is None:
        return {"ok": False, "busy": True, "error": reason}
    try:
        return _send_message(conversation_id, content, message_type, auto_sender_uid)
    except safety_guard.OutboundStopped as exc:
        return {"ok": False, "blocked": True, "error": str(exc)}
    except safety_guard.ReviewRequired as exc:
        return {"ok": False, "review_required": True, "error": str(exc)}
    finally:
        safety_guard.release_outbound(token)


def _send_message(conversation_id: str, content: str, message_type: str,
                  auto_sender_uid: Optional[str]) -> dict:
    """发送消息到指定会话（敏感词/冷却/作息/日时硬配额/最小间隔/连续失败熔断全套保护）。"""
    global _consec_send_fails
    from app.services import sensitive_words as sw, safety_guard
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        return {"ok": False, "cooldown_active": True,
                "error": cd["reason"] if cd.get("manual_stop") else
                f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不发送消息"}
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        return {"ok": False, "outside_active_hours": True, "error": hours_msg}
    allowed, quota_msg = safety_guard.check_dm_quotas()
    if not allowed:
        return {"ok": False, "quota_exceeded": True,
                "review_required": quota_msg == safety_guard.REVIEW_REASON, "error": quota_msg}
    iv_ok, wait_sec = safety_guard.check_dm_interval()
    if not iv_ok:
        return {"ok": False, "rate_limited": True,
                "error": f"发送过于频繁，请等待 {wait_sec} 秒后再发（受最小发送间隔护栏保护）"}
    clean_content, blocked = sw.sanitize_message(content)
    if blocked:
        return {"ok": False, "error": f"消息触发敏感词拦截：{blocked}"}
    acc = _get_active_account()
    if not acc:
        return {"ok": False, "error": "未激活账号，请先在账号管理激活"}
    url = "https://www.douyin.com/aweme/v1/web/im/send_message/"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
        "Content-Type": "application/json",
    }
    payload = {
        "conversation_id": conversation_id,
        "conversation_short_id": 0,
        "content_type": 0 if message_type == "text" else 2,
        "content": json.dumps({"text": clean_content}),
        "extend": json.dumps({"sender": acc["uid"]}),
    }
    max_consec = safety_guard.get_guard_config()["max_consecutive_fails"]
    row = DMLog(sec_uid="", message=clean_content[:200])
    safety_guard.reserve_outbound(row, conversation_id=conversation_id,
                                  account_id=acc.get("account_id"), auto_sender_uid=auto_sender_uid)
    try:
        from app.services import proxy_pool
        r = requests.post(url, headers=headers, cookies=acc["cookies"], json=payload,
                          proxies=proxy_pool.get_requests_proxies(), timeout=10, verify=False)
        data = r.json()
    except (requests.RequestException, OSError, ValueError, RuntimeError) as exc:
        _consec_send_fails += 1
        if safety_guard.is_circuit_breaker_enabled() and (
            safety_guard.detect_risk_signal(str(exc)) or _consec_send_fails >= max_consec
        ):
            safety_guard.trip_circuit_breaker("消息发送", type(exc).__name__)
            _consec_send_fails = 0
        raise safety_guard.ReviewRequired(safety_guard.REVIEW_REASON) from exc
    code = data.get("status_code") if isinstance(data, dict) else None
    confirmed = type(code) is int and getattr(r, "status_code", None) == 200
    if confirmed and code == 0:
        safety_guard.finish_outbound(row)
        _consec_send_fails = 0
        return {"ok": True}
    detail = data.get("status_msg") if isinstance(data, dict) else None
    err = f"{code}: {detail or '发送失败'}"
    _consec_send_fails += 1
    if safety_guard.is_circuit_breaker_enabled() and (
        safety_guard.detect_risk_signal(err) or _consec_send_fails >= max_consec
    ):
        why = err if safety_guard.detect_risk_signal(err) else f"连续失败 {_consec_send_fails} 次（{err}）"
        safety_guard.trip_circuit_breaker("消息发送", why)
        _consec_send_fails = 0
    if not confirmed:
        raise safety_guard.ReviewRequired(safety_guard.REVIEW_REASON)
    safety_guard.finish_outbound(row, rejection=err)
    return {"ok": False, "error": err}
