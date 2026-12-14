"""直播间监控：WebSocket 连接 webcast，实时抓弹幕/进场，关键词筛线索。

协议：
- WSS URL: wss://webcast5-ws-web-lf.douyin.com/webcast/im/push/v2/...
- 二进制帧: PushFrame(field 8=payload) → gzip 解压 → Response(field 1=repeated Message)
- Message(field 1=method, field 2=payload) → ChatMessage / MemberMessage / LikeMessage / SocialMessage
- 心跳: 定期发送 PushFrame{ payload_type: "hb" }
"""
import asyncio
import gzip
import json
import time
from typing import Optional

import websockets
from sqlmodel import Session, select

from app.db import engine
from app.models import LiveRoom, LiveMessageLog, LiveLead
from app.schemas import log

WSS_URL_TEMPLATE = (
    "wss://webcast5-ws-web-lf.douyin.com/webcast/im/push/v2/"
    "?app_name=douyin_web&version_code=180800&webcast_sdk_version=1.0.14-beta.0"
    "&update_version_code=1.0.14-beta.0&compress=gzip&device_platform=web"
    "&cookie_enabled=true&screen_width=1920&screen_height=1080"
    "&browser_language=zh-CN&browser_platform=Win32&browser_name=Mozilla"
    "&browser_version=5.0&web_rid={web_rid}&room_id={room_id}"
    "&enter_from_merge=web_live&identity=audience"
)

INTERESTED_METHODS = {
    "WebcastChatMessage": "弹幕",
    "WebcastMemberMessage": "进场",
    "WebcastLikeMessage": "点赞",
    "WebcastSocialMessage": "关注",
}


# ---------------- 纯 Python Protobuf Wire 解析器（无需缺失的 PushFrame pb2） ----------------
def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 70:
            raise ValueError("varint overflow")
    raise ValueError("truncated varint")


def _decode_wire_fields(buf: bytes) -> dict[int, list]:
    """解析 protobuf wire-format 字段，返回 {field_number: [values...]}。"""
    fields: dict[int, list] = {}
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:  # varint
            val, pos = _read_varint(buf, pos)
        elif wire_type == 1:  # 64-bit
            if pos + 8 > n:
                break
            val = buf[pos:pos + 8]
            pos += 8
        elif wire_type == 2:  # length-delimited
            length, pos = _read_varint(buf, pos)
            if pos + length > n:
                break
            val = buf[pos:pos + length]
            pos += length
        elif wire_type == 5:  # 32-bit
            if pos + 4 > n:
                break
            val = buf[pos:pos + 4]
            pos += 4
        else:
            break
        fields.setdefault(field_num, []).append(val)
    return fields


def _first_bytes(fields: dict, num: int) -> bytes:
    vals = fields.get(num)
    if vals and isinstance(vals[0], (bytes, bytearray)):
        return bytes(vals[0])
    return b""


def _first_str(fields: dict, num: int) -> str:
    raw = _first_bytes(fields, num)
    return raw.decode("utf-8", errors="ignore") if raw else ""


def _first_int(fields: dict, num: int, default: int = 0) -> int:
    vals = fields.get(num)
    if vals and isinstance(vals[0], int):
        return vals[0]
    return default


def _parse_user(raw: bytes) -> dict:
    if not raw:
        return {}
    f = _decode_wire_fields(raw)
    # 抖音 Webcast User: 1=id(uint64), 3=nickname(str), 46=sec_uid(str)
    uid = _first_int(f, 1, 0)
    nick = _first_str(f, 3)
    sec_uid = _first_str(f, 46)
    return {"id": str(uid) if uid else "", "nickname": nick, "secUid": sec_uid}


def decode_webcast_frame(data: bytes) -> list[dict]:
    """解析抖音直播 PushFrame 二进制帧，返回标准化消息列表。"""
    outer = _decode_wire_fields(data)
    payload = _first_bytes(outer, 8)  # PushFrame.payload = field 8
    if not payload:
        return []
    if payload[:2] == b"\x1f\x8b":
        try:
            payload = gzip.decompress(payload)
        except Exception:
            return []

    resp = _decode_wire_fields(payload)
    out = []
    for raw_msg in resp.get(1, []):  # Response.messages_list = field 1
        if not isinstance(raw_msg, (bytes, bytearray)):
            continue
        mf = _decode_wire_fields(bytes(raw_msg))
        method = _first_str(mf, 1)
        mpayload = _first_bytes(mf, 2)
        if method not in INTERESTED_METHODS or not mpayload:
            continue
        pf = _decode_wire_fields(mpayload)
        msg_type = INTERESTED_METHODS[method]
        if method == "WebcastChatMessage":
            # ChatMessage: 2=user, 3=content
            user = _parse_user(_first_bytes(pf, 2))
            text = _first_str(pf, 3)
        elif method == "WebcastMemberMessage":
            # MemberMessage: 2=user, 11=action_description
            user = _parse_user(_first_bytes(pf, 2))
            text = _first_str(pf, 11) or "进入直播间"
        elif method == "WebcastLikeMessage":
            # LikeMessage: 2=count, 5=user
            user = _parse_user(_first_bytes(pf, 5))
            text = f"点赞 x{_first_int(pf, 2, 1)}"
        else:  # WebcastSocialMessage: 2=user
            user = _parse_user(_first_bytes(pf, 2))
            text = "关注了主播"
        if user.get("id") or user.get("nickname"):
            out.append({"method": method, "msg_type": msg_type, "user": user, "text": text})
    return out


class LiveRoomMonitor:
    """单个直播间的监控连接。"""

    def __init__(self, room_id: str, web_rid: str, anchor_name: str,
                 filter_config: dict, on_exit=None):
        self.room_id = room_id
        self.web_rid = web_rid
        self.anchor_name = anchor_name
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
        """启动监控：建立 WSS 连接 + 心跳 + 消息处理循环。"""
        self._running = True
        final_status = "已停止"
        url = WSS_URL_TEMPLATE.format(web_rid=self.web_rid, room_id=self.room_id)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Origin": "https://live.douyin.com",
        }
        try:
            self.ws = await websockets.connect(
                url, additional_headers=headers, ping_interval=10, open_timeout=15
            )
            log(f"【直播监控】已连接直播间 room_id={self.room_id}", "info")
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
            if self._running:
                final_status = "连接断开"
            log(f"【直播监控】连接断开 room_id={self.room_id}", "warn")
        except Exception as e:
            self.last_error = str(e)[:200]
            final_status = "连接断开"
            log(f"【直播监控】异常 room_id={self.room_id}: {e}", "error")
            from app.services import safety_guard
            err_l = self.last_error.lower()
            if safety_guard.is_circuit_breaker_enabled() and (
                safety_guard.detect_risk_signal(err_l) or "403" in err_l or "401" in err_l
            ):
                safety_guard.trip_circuit_breaker("直播监控", self.last_error)
        finally:
            await self.stop(status=final_status)
            if self._on_exit:
                self._on_exit(self.room_id)

    async def stop(self, status: str = "已停止"):
        """停止监控并同步数据库状态。"""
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
            room = s.exec(select(LiveRoom).where(
                LiveRoom.room_id == self.room_id)).first()
            if room:
                room.status = status
                room.total_messages = (room.total_messages or 0) + self.total_messages
                room.total_leads = (room.total_leads or 0) + self.total_leads
                room.last_error = self.last_error
                self.total_messages = 0
                self.total_leads = 0
                s.add(room); s.commit()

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
            log(f"【直播监控·护栏】room_id={self.room_id} {reason_txt}，自动停止以保护账号", "warn")
            await self.stop(status="已停止")

    async def _send_heartbeat(self):
        """定期发送心跳帧，并顺检熔断冷却与作息边界。"""
        from app.services import safety_guard
        while self._running and self.ws:
            if safety_guard.get_cooldown_status()["active"] or not safety_guard.check_active_hours()[0]:
                log(f"【直播监控·护栏】room_id={self.room_id} 检测到熔断冷却或非作息时段，立即断开连接", "warn")
                await self.stop(status="已停止")
                break
            try:
                hb = b"\x0a\x02hb"  # PushFrame field 1 (payload_type): "hb"
                await self.ws.send(hb)
            except Exception:
                break
            await asyncio.sleep(10)

    async def _handle_binary(self, data: bytes):
        """处理二进制 PushFrame 消息。"""
        try:
            items = decode_webcast_frame(data)
            for item in items:
                await self._process_message(item["user"], item["text"], item["msg_type"])
        except Exception as e:
            self.last_error = f"帧解析异常: {e}"[:200]

    async def _handle_text(self, text: str):
        """处理文本消息。"""
        pass

    async def _process_message(self, user: dict, text: str, msg_type: str):
        """处理单条直播消息：落库日志 + 关键词/黑名单筛选线索。"""
        self.total_messages += 1
        user_uid = str(user.get("id", ""))
        user_nickname = user.get("nickname", "")
        sec_uid = user.get("secUid", "") if isinstance(user.get("secUid"), str) else ""

        hit_kw = self._match_lead_keyword(text)
        is_lead = bool(hit_kw)

        with Session(engine) as s:
            s.add(LiveMessageLog(
                room_id=self.room_id, user_uid=user_uid,
                user_nickname=user_nickname, message=text[:200],
                message_type=msg_type, create_time=int(time.time()),
                hit_keyword=hit_kw, is_lead=is_lead,
            ))
            if is_lead:
                self.total_leads += 1
                s.add(LiveLead(
                    room_id=self.room_id, anchor_name=self.anchor_name,
                    user_uid=user_uid, user_sec_uid=sec_uid,
                    user_nickname=user_nickname,
                    message=text[:200], message_type=msg_type,
                    hit_keyword=hit_kw, create_time=int(time.time()),
                ))
            s.commit()

        if is_lead:
            log(f"【直播监控】新线索：{user_nickname}：{text[:50]}（命中:{hit_kw}）", "info")

    def _check_keywords(self, text: str) -> str:
        keywords = self.filter_config.get("keywords", [])
        if isinstance(keywords, str):
            keywords = [k.strip() for k in keywords.split(",") if k.strip()]
        for kw in keywords:
            if kw and kw in text:
                return kw
        return ""

    def _match_lead_keyword(self, text: str) -> str:
        """检查是否构成线索（命中关键词且未命中黑名单）。"""
        hit = self._check_keywords(text)
        if not hit:
            return ""
        blacklist = self.filter_config.get("blacklist", [])
        if isinstance(blacklist, str):
            blacklist = [b.strip() for b in blacklist.split(",") if b.strip()]
        for bl in blacklist:
            if bl and bl in text:
                return ""
        return hit


# ---------------- 监控管理器（多直播间） ----------------
class LiveMonitorManager:
    """管理多个直播间的监控任务。"""

    def __init__(self):
        self.monitors: dict[str, LiveRoomMonitor] = {}  # room_id -> monitor

    async def start_room(self, room_id: str) -> dict:
        """启动指定直播间的监控（受冷却期与最大并发数保护）。"""
        from app.services import safety_guard
        cd = safety_guard.get_cooldown_status()
        if cd["active"]:
            return {"ok": False, "cooldown_active": True,
                    "error": f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不启动直播监控"}
        in_hours, hours_msg = safety_guard.check_active_hours()
        if not in_hours:
            return {"ok": False, "outside_active_hours": True, "error": hours_msg}
        if room_id in self.monitors:
            return {"ok": False, "error": "该直播间已在监控中"}
        max_m = safety_guard.get_guard_config()["max_monitors"]
        active_total = safety_guard.get_active_monitor_count()
        if active_total >= max_m:
            return {"ok": False, "error": f"已达全局最大并发监控上限（当前 {active_total}/{max_m}，直播间+粉丝群合并计数），请先停止其他监控再启动"}

        with Session(engine) as s:
            room = s.exec(select(LiveRoom).where(
                LiveRoom.room_id == room_id)).first()
            if not room:
                return {"ok": False, "error": "直播间不存在"}
            filter_config = json.loads(room.filter_config or "{}")
            monitor = LiveRoomMonitor(
                room_id=room.room_id, web_rid=room.web_rid,
                anchor_name=room.anchor_name, filter_config=filter_config,
                on_exit=lambda rid: self.monitors.pop(rid, None),
            )
            self.monitors[room_id] = monitor
            room.status = "监控中"
            room.last_error = ""
            s.add(room); s.commit()

        asyncio.create_task(monitor.start())
        log(f"【直播监控】启动监控 room_id={room_id}", "info")
        return {"ok": True}

    async def stop_room(self, room_id: str) -> dict:
        """停止指定直播间的监控。"""
        monitor = self.monitors.pop(room_id, None)
        if monitor:
            await monitor.stop(status="已停止")
            return {"ok": True}
        # 即使内存无任务，也兜底把数据库状态重置为已停止
        with Session(engine) as s:
            room = s.exec(select(LiveRoom).where(LiveRoom.room_id == room_id)).first()
            if room and room.status != "已停止":
                room.status = "已停止"
                s.add(room); s.commit()
                return {"ok": True}
        return {"ok": False, "error": "该直播间不在监控中"}

    async def stop_all(self):
        """停止所有监控。"""
        for room_id in list(self.monitors.keys()):
            await self.stop_room(room_id)

    def get_status(self) -> dict:
        """获取所有监控任务的状态。"""
        return {
            "total": len(self.monitors),
            "rooms": [
                {
                    "room_id": m.room_id,
                    "anchor_name": m.anchor_name,
                    "total_messages": m.total_messages,
                    "total_leads": m.total_leads,
                    "running": m._running,
                    "last_error": m.last_error,
                }
                for m in self.monitors.values()
            ],
        }


# 全局单例
monitor_manager = LiveMonitorManager()
