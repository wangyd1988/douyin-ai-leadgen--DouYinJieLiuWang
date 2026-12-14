"""消息管理：会话列表 / 消息列表 / 发送消息。"""
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.db import get_session
from app.models import Conversation, Message
from app.services import message_service

router = APIRouter(prefix="/api/messages", tags=["messages"])


class SyncIn(BaseModel):
    pass


class SendMessageIn(BaseModel):
    conversation_id: Optional[str] = None
    content: Optional[str] = None
    text: Optional[str] = None    # 兼容前端/调用方传 text 字段
    message_type: str = "text"    # text/card/sticker
    card_id: Optional[int] = None


@router.get("/conversations")
def list_conversations(s: Session = Depends(get_session)):
    rows = s.exec(select(Conversation).order_by(
        Conversation.last_message_time.desc())).all()
    return {"total": len(rows), "items": [
        {"id": r.id, "conversation_id": r.conversation_id,
         "conversation_short_id": r.conversation_short_id,
         "participant_uid": r.participant_uid,
         "participant_nickname": r.participant_nickname,
         "last_message": r.last_message,
         "unread_count": r.unread_count,
         "updated_at": r.updated_at}
        for r in rows
    ]}


@router.post("/sync")
def sync_conversations():
    """从抖音拉取最新会话列表。"""
    result = message_service.sync_all()
    return result


@router.get("/{conversation_id}")
def get_messages(conversation_id: str, s: Session = Depends(get_session)):
    """获取指定会话的本地消息缓存。"""
    rows = s.exec(select(Message).where(
        Message.conversation_id == conversation_id).order_by(
        Message.server_msg_id.desc()).limit(100)).all()
    rows = list(reversed(rows))
    return {"total": len(rows), "items": [
        {"id": r.id, "server_msg_id": r.server_msg_id,
         "client_msg_id": r.client_msg_id,
         "message_type": r.message_type,
         "content": r.content,
         "content_parsed": r.content_parsed,
         "sender_uid": r.sender_uid,
         "sender_nickname": r.sender_nickname,
         "send_time": r.send_time}
        for r in rows
    ]}


@router.post("/{conversation_id}/fetch")
def fetch_remote_messages(conversation_id: str):
    """从抖音拉取指定会话的最新消息（受熔断冷却与作息时段保护）。"""
    from app.services import safety_guard
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        return {"ok": False, "cooldown_active": True, "fetched": 0, "new": 0,
                "error": f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不拉取消息"}
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        return {"ok": False, "outside_active_hours": True, "fetched": 0, "new": 0, "error": hours_msg}
    try:
        msgs = message_service.fetch_messages(conversation_id)
    except safety_guard.RiskControlTripped as e:
        return {"ok": False, "circuit_broken": True, "fetched": 0, "new": 0, "error": str(e)}
    new_count = message_service.save_messages(conversation_id, msgs)
    return {"ok": True, "fetched": len(msgs), "new": new_count}


@router.post("/{conversation_id}/read")
def mark_read(conversation_id: str, s: Session = Depends(get_session)):
    row = s.exec(select(Conversation).where(
        Conversation.conversation_id == conversation_id)).first()
    if row:
        row.unread_count = 0
        s.add(row); s.commit()
    return {"ok": True}


@router.post("/{conversation_id}/send")
def send_message(conversation_id: str, payload: SendMessageIn, s: Session = Depends(get_session)):
    """发送消息到指定会话（支持纯文本或附带图文卡片）。"""
    body = (payload.content if payload.content is not None else payload.text) or ""
    msg_type = payload.message_type
    if payload.card_id:
        from app.models import DMCard
        card = s.get(DMCard, payload.card_id)
        if not card:
            raise HTTPException(404, "卡片不存在")
        parts = [f"【{card.title}】" if card.title else "", card.desc or "", card.link_url or ""]
        card_text = " ".join(p for p in parts if p).strip()
        body = "\n".join(p for p in (body.strip(), card_text) if p)
        msg_type = "card"
    if not body.strip():
        raise HTTPException(400, "消息内容不能为空")
    return message_service.send_message(conversation_id, body, msg_type)
