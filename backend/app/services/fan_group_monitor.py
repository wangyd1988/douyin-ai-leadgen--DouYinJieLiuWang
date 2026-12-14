"""粉丝群监控：WebSocket 连接 frontier，抓群消息和新成员，转线索。

协议：
- WSS URL: wss://frontier-im.douyin.com/ws/v2?aid=2306&device_platform=web&identity=audience
- 认证：优先携带绑定账号（Account / FgAccount）的 Cookie
- 消息格式：Response_pb2.Response → body.new_message_notify.message
- 群消息：conversation_id 以 "1:" 开头，后跟群 ID
"""
import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Optional

import websockets
from sqlmodel import Session, select

from app.db import engine
from app.models import FgGroup, FgLead, FgMessageLog, Account, FgAccount
from app.schemas import log

WSS_URL = (
    "wss://frontier-im.douyin.com/ws/v2"
    "?aid=2306&device_platform=web&identity=audience"
)


def _load_account_cookie_header(account_id: Optional[int]) -> str:
    """从 Account 或 FgAccount 读取 Cookie 头字符串。"""
    if not account_id:
        return ""
    with Session(engine) as s:
        acc = s.get(Account, account_id) or s.get(FgAccount, account_id)
        if not acc or not acc.cookies:
            return ""
        try:
            items = json.loads(acc.cookies)
            if isinstance(items, list):
                return "; ".join(f"{c['name']}={c['value']}" for c in items if "name" in c and "value" in c)
            if isinstance(items, dict):
                return "; ".join(f"{k}={v}" for k, v in items.items())
        except Exception:
            pass
    return ""


def parse_fan_group_payload(data: bytes) -> Optional[dict]:
    """解析 Response_pb2 二进制群消息，提取标准化字段。"""
    from app.dysp.static import Response_pb2 as RespProto
    from google.protobuf.json_format import MessageToDict

    msg = RespProto.Response()
    msg.ParseFromString(data)
    msg_dict = MessageToDict(msg, preserving_proto_field_name=True)

    body = msg_dict.get("body", {})
    notify = body.get("new_message_notify") or {}
    inner = notify.get("message") or body
    conv_id = inner.get("conversation_id") or notify.get("conversation_id") or ""
    if not conv_id:
        return None

    sender_uid = str(inner.get("sender") or inner.get("sender_uid") or "")
    content = inner.get("content", "")
    server_msg_id = int(inner.get("server_message_id") or 0)
    message_time = int(inner.get("create_time") or time.time())
    try:
        cdata = json.loads(content)
        text = cdata.get("text", "") if isinstance(cdata, dict) else str(cdata)
    except Exception:
        text = content if isinstance(content, str) else ""

    return {
        "conversation_id": conv_id,
        "sender_uid": sender_uid,
        "content": content,
        "text": text,
        "server_message_id": server_msg_id,
        "message_time": message_time,
    }


class FanGroupMonitor:
    """单个粉丝群的监控连接。"""

    def __init__(self, group_id: str, conversation_id: str, group_name: str,
                 account_id: Optional[int], filter_config: dict, on_exit=None):
        self.group_id = group_id
        self.conversation_id = conversation_id
        self.group_name = group_name
        self.account_id = account_id
        self.filter_config = filter_config or {}
        self._on_exit = on_exit
        self.ws = None
        self._running = False
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._ttl_task: Optional[asyncio.Task] = None
        self.total_messages = 0
        self.total_leads = 0
        self.last_error = ""

    async def start(self):
        """启动监控。"""
        self._running = True
        url = WSS_URL
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Origin": "https://www.douyin.com",
        }
        cookie_hdr = _load_account_cookie_header(self.account_id)
        if cookie_hdr:
            headers["Cookie"] = cookie_hdr

        try:
            self.ws = await websockets.connect(
                url, additional_headers=headers, ping_interval=10, open_timeout=15
            )
            log(f"【粉丝群监控】已连接群 group_id={self.group_id}", "info")
            self._heartbeat_task = asyncio.create_task(self._send_heartbeat())
            self._ttl_task = asyncio.create_task(self._auto_stop_timer())

            async for message in self.ws:
                if not self._running:
                    break
                if isinstance(message, bytes):
                    await self._handle_binary(message)
                elif isinstance(message, str):
                    await self._handle_text(message)
        except websockets.exceptions.ConnectionClosed:
            log(f"【粉丝群监控】连接断开 group_id={self.group_id}", "warn")
        except Exception as e:
            self.last_error = str(e)[:200]
            log(f"【粉丝群监控】异常 group_id={self.group_id}: {e}", "error")
            from app.services import safety_guard
            err_l = self.last_error.lower()
            if safety_guard.is_circuit_breaker_enabled() and (
                safety_guard.detect_risk_signal(err_l) or "403" in err_l or "401" in err_l
            ):
                safety_guard.trip_circuit_breaker("粉丝群监控", self.last_error)
        finally:
            await self.stop()
            if self._on_exit:
                self._on_exit(self.group_id)

    async def stop(self):
        """停止监控并同步数据库状态与统计。"""
        self._running = False
        if self._heartbeat_task and self._heartbeat_task is not asyncio.current_task():
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
            self._heartbeat_task = None
        if self._ttl_task and self._ttl_task is not asyncio.current_task():
            self._ttl_task.cancel()
            try:
                await self._ttl_task
            except asyncio.CancelledError:
                pass
            self._ttl_task = None
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None
        with Session(engine) as s:
            group = s.exec(select(FgGroup).where(
                FgGroup.group_id == self.group_id)).first()
            if group:
                group.status = "已停止"
                group.total_messages = (group.total_messages or 0) + self.total_messages
                group.total_leads = (group.total_leads or 0) + self.total_leads
                self.total_messages = 0
                self.total_leads = 0
                s.add(group); s.commit()

    async def _auto_stop_timer(self):
        """单次最长挂机时长 + 夜间作息边界自动停止：取两者先到者自动断开。"""
        from app.services import safety_guard
        max_mins = safety_guard.get_guard_config()["max_monitor_minutes"]
        ttl_sec = max_mins * 60
        until_quiet = safety_guard.seconds_until_quiet_hours()
        if until_quiet is not None and until_quiet < ttl_sec:
            wait_sec = until_quiet
            reason_txt = "进入非作息保护时段"
        else:
            wait_sec = ttl_sec
            reason_txt = f"达到单次最长监控时长（{max_mins} 分钟）"
        if wait_sec > 0:
            await asyncio.sleep(wait_sec)
        if self._running:
            log(f"【粉丝群监控·护栏】group_id={self.group_id} {reason_txt}，自动停止以保护账号", "warn")
            await self.stop()

    async def _send_heartbeat(self):
        """定期发送心跳帧，并顺检熔断冷却与作息边界。"""
        from app.services import safety_guard
        while self._running and self.ws:
            if safety_guard.get_cooldown_status()["active"] or not safety_guard.check_active_hours()[0]:
                log(f"【粉丝群监控·护栏】group_id={self.group_id} 检测到熔断冷却或非作息时段，立即断开连接", "warn")
                await self.stop()
                break
            try:
                await self.ws.send(json.dumps({"type": "hb"}))
            except Exception:
                break
            await asyncio.sleep(10)

    async def _handle_binary(self, data: bytes):
        """处理二进制消息（群消息 protobuf）。"""
        try:
            parsed = parse_fan_group_payload(data)
            if not parsed:
                return
            conv_id = parsed["conversation_id"]
            if not conv_id.startswith("1:"):
                return  # 非群消息
            parts = conv_id.split(":")
            gid = parts[2] if len(parts) >= 3 else ""
            if gid != self.group_id and conv_id != self.conversation_id:
                return

            text = parsed["text"]
            sender_uid = parsed["sender_uid"]
            content = parsed["content"]
            server_msg_id = parsed["server_message_id"]
            message_time = parsed["message_time"]

            self.total_messages += 1
            hit_kw = self._match_lead_keyword(text)
            is_lead = bool(hit_kw)

            with Session(engine) as s:
                s.add(FgMessageLog(
                    group_id=self.group_id, conversation_id=self.conversation_id or conv_id,
                    account_id=self.account_id, user_uid=sender_uid,
                    message=text[:200], message_type="群消息",
                    server_message_id=server_msg_id, message_time=message_time,
                    hit_keyword=hit_kw, is_lead=is_lead,
                ))
                if is_lead:
                    self.total_leads += 1
                    s.add(FgLead(
                        group_id=self.group_id, conversation_id=self.conversation_id or conv_id,
                        account_id=self.account_id,
                        user_uid=sender_uid, user_nickname="",
                        message_text=text[:200], message_type="群消息",
                        raw_message=content[:500], server_message_id=server_msg_id,
                        message_time=message_time, hit_keyword=hit_kw,
                        create_time=int(time.time()),
                    ))
                grp = s.exec(select(FgGroup).where(FgGroup.group_id == self.group_id)).first()
                if grp:
                    grp.last_message_time = datetime.now(timezone.utc)
                    s.add(grp)
                s.commit()

            if is_lead:
                log(f"【粉丝群监控】新线索（群 {self.group_name}）：{text[:50]}（命中:{hit_kw}）", "info")
        except Exception as e:
            self.last_error = f"消息解析异常: {e}"[:200]

    async def _handle_text(self, text: str):
        pass

    def _match_lead_keyword(self, text: str) -> str:
        keywords = self.filter_config.get("keywords", [])
        if isinstance(keywords, str):
            keywords = [k.strip() for k in keywords.split(",") if k.strip()]
        hit = ""
        for kw in keywords:
            if kw and kw in text:
                hit = kw
                break
        if not hit:
            return ""
        blacklist = self.filter_config.get("blacklist", [])
        if isinstance(blacklist, str):
            blacklist = [b.strip() for b in blacklist.split(",") if b.strip()]
        for bl in blacklist:
            if bl and bl in text:
                return ""
        return hit


# ---------------- 监控管理器（多群） ----------------
class FanGroupMonitorManager:
    """管理多个粉丝群的监控任务。"""

    def __init__(self):
        self.monitors: dict[str, FanGroupMonitor] = {}  # group_id -> monitor

    async def start_group(self, group_id: str) -> dict:
        """启动指定群的监控（受冷却期与最大并发数保护）。"""
        from app.services import safety_guard
        cd = safety_guard.get_cooldown_status()
        if cd["active"]:
            return {"ok": False, "cooldown_active": True,
                    "error": f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不启动粉丝群监控"}
        in_hours, hours_msg = safety_guard.check_active_hours()
        if not in_hours:
            return {"ok": False, "outside_active_hours": True, "error": hours_msg}
        if group_id in self.monitors:
            return {"ok": False, "error": "该群已在监控中"}
        max_m = safety_guard.get_guard_config()["max_monitors"]
        active_total = safety_guard.get_active_monitor_count()
        if active_total >= max_m:
            return {"ok": False, "error": f"已达全局最大并发监控上限（当前 {active_total}/{max_m}，直播间+粉丝群合并计数），请先停止其他监控再启动"}

        with Session(engine) as s:
            group = s.exec(select(FgGroup).where(
                FgGroup.group_id == group_id)).first()
            if not group:
                return {"ok": False, "error": "群不存在"}
            filter_config = json.loads(group.filter_config or "{}")
            monitor = FanGroupMonitor(
                group_id=group.group_id, conversation_id=group.conversation_id,
                group_name=group.group_name, account_id=group.account_id,
                filter_config=filter_config,
                on_exit=lambda gid: self.monitors.pop(gid, None),
            )
            self.monitors[group_id] = monitor
            group.status = "监控中"
            s.add(group); s.commit()

        asyncio.create_task(monitor.start())
        log(f"【粉丝群监控】启动监控 group_id={group_id}", "info")
        return {"ok": True}

    async def stop_group(self, group_id: str) -> dict:
        """停止指定群的监控。"""
        monitor = self.monitors.pop(group_id, None)
        if monitor:
            await monitor.stop()
            return {"ok": True}
        with Session(engine) as s:
            group = s.exec(select(FgGroup).where(FgGroup.group_id == group_id)).first()
            if group and group.status != "已停止":
                group.status = "已停止"
                s.add(group); s.commit()
                return {"ok": True}
        return {"ok": False, "error": "该群不在监控中"}

    async def stop_all(self):
        """停止所有监控。"""
        for group_id in list(self.monitors.keys()):
            await self.stop_group(group_id)

    def get_status(self) -> dict:
        """获取所有监控任务的状态。"""
        return {
            "total": len(self.monitors),
            "groups": [
                {
                    "group_id": m.group_id,
                    "group_name": m.group_name,
                    "total_messages": m.total_messages,
                    "total_leads": m.total_leads,
                    "running": m._running,
                    "last_error": m.last_error,
                }
                for m in self.monitors.values()
            ],
        }


# 全局单例
fan_group_manager = FanGroupMonitorManager()
