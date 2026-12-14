"""直播间监控：CRUD + 启停 + 状态 + 线索查询。"""
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.db import get_session
from app.models import LiveRoom, LiveLead
from app.services import live_monitor
from app.schemas import log

router = APIRouter(prefix="/api/live-rooms", tags=["live-rooms"])


class LiveRoomIn(BaseModel):
    room_id: str = ""               # 直播间 room_id
    web_rid: str = ""               # web_rid（从直播间 URL 提取）
    anchor_name: str = ""           # 主播名
    anchor_sec_uid: str = ""
    filter_config: dict = {}        # {keywords: [...], blacklist: [...]}
    use_global_filter: bool = True


@router.get("")
def list_rooms(s: Session = Depends(get_session)):
    rows = s.exec(select(LiveRoom).order_by(LiveRoom.id.desc())).all()
    return {"total": len(rows), "items": [
        {"id": r.id, "room_id": r.room_id, "web_rid": r.web_rid,
         "anchor_name": r.anchor_name, "anchor_sec_uid": r.anchor_sec_uid,
         "status": r.status,
         "filter_config": json.loads(r.filter_config or "{}"),
         "use_global_filter": r.use_global_filter,
         "total_messages": r.total_messages, "total_leads": r.total_leads,
         "last_error": r.last_error,
         "created_at": r.created_at}
        for r in rows
    ]}


@router.post("")
def add_room(payload: LiveRoomIn, s: Session = Depends(get_session)):
    if not payload.room_id.strip() and not payload.web_rid.strip():
        raise HTTPException(400, "room_id 或 web_rid 至少填一个")
    room_id = payload.room_id.strip() or payload.web_rid.strip()
    exist = s.exec(select(LiveRoom).where(LiveRoom.room_id == room_id)).first()
    if exist:
        raise HTTPException(400, f"直播间 {room_id} 已存在")
    room = LiveRoom(
        room_id=room_id, web_rid=payload.web_rid.strip(),
        anchor_name=payload.anchor_name, anchor_sec_uid=payload.anchor_sec_uid,
        filter_config=json.dumps(payload.filter_config, ensure_ascii=False),
        use_global_filter=payload.use_global_filter,
    )
    s.add(room); s.commit(); s.refresh(room)
    return {"id": room.id, "ok": True}


@router.put("/{room_id}")
def update_room(room_id: str, payload: LiveRoomIn, s: Session = Depends(get_session)):
    room = s.exec(select(LiveRoom).where(LiveRoom.room_id == room_id)).first()
    if not room:
        raise HTTPException(404, "直播间不存在")
    room.web_rid = payload.web_rid
    room.anchor_name = payload.anchor_name
    room.anchor_sec_uid = payload.anchor_sec_uid
    room.filter_config = json.dumps(payload.filter_config, ensure_ascii=False)
    room.use_global_filter = payload.use_global_filter
    s.add(room); s.commit()
    return {"ok": True}


@router.delete("/{room_id}")
async def delete_room(room_id: str, s: Session = Depends(get_session)):
    room = s.exec(select(LiveRoom).where(LiveRoom.room_id == room_id)).first()
    if not room:
        raise HTTPException(404, "直播间不存在")
    if room_id in live_monitor.monitor_manager.monitors:
        await live_monitor.monitor_manager.stop_room(room_id)
    s.delete(room); s.commit()
    return {"ok": True}


@router.post("/{room_id}/start")
async def start_monitor(room_id: str):
    result = await live_monitor.monitor_manager.start_room(room_id)
    return result


@router.post("/{room_id}/stop")
async def stop_monitor(room_id: str):
    result = await live_monitor.monitor_manager.stop_room(room_id)
    return result


@router.get("/status")
def monitor_status():
    return live_monitor.monitor_manager.get_status()


@router.get("/{room_id}/leads")
def room_leads(room_id: str, s: Session = Depends(get_session)):
    stmt = select(LiveLead)
    if room_id not in ("-", "all"):
        stmt = stmt.where(LiveLead.room_id == room_id)
    rows = s.exec(stmt.order_by(LiveLead.id.desc()).limit(200)).all()
    return {"total": len(rows), "items": [
        {"id": r.id, "room_id": r.room_id, "anchor_name": r.anchor_name,
         "user_uid": r.user_uid, "user_nickname": r.user_nickname,
         "user_avatar": r.user_avatar, "message": r.message[:100],
         "message_type": r.message_type, "hit_keyword": r.hit_keyword,
         "status": r.status, "create_time": r.create_time}
        for r in rows
    ]}
