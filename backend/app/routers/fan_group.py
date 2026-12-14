"""粉丝群监控：CRUD + 启停 + 状态 + 线索查询。"""
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.db import get_session
from app.models import FgGroup, FgLead
from app.services import fan_group_monitor as fg_monitor
from app.schemas import log

router = APIRouter(prefix="/api/fan-groups", tags=["fan-groups"])


class FanGroupIn(BaseModel):
    group_id: str = ""
    conversation_id: str = ""
    group_name: str = ""
    account_id: Optional[int] = None
    filter_config: dict = {}
    use_global_filter: bool = True


@router.get("")
def list_groups(s: Session = Depends(get_session)):
    rows = s.exec(select(FgGroup).order_by(FgGroup.id.desc())).all()
    return {"total": len(rows), "items": [
        {"id": r.id, "group_id": r.group_id, "conversation_id": r.conversation_id,
         "group_name": r.group_name, "account_id": r.account_id,
         "status": r.status,
         "filter_config": json.loads(r.filter_config or "{}"),
         "use_global_filter": r.use_global_filter,
         "total_messages": r.total_messages, "total_leads": r.total_leads,
         "last_message_time": r.last_message_time,
         "created_at": r.created_at}
        for r in rows
    ]}


@router.post("")
def add_group(payload: FanGroupIn, s: Session = Depends(get_session)):
    if not payload.group_id.strip() and not payload.conversation_id.strip():
        raise HTTPException(400, "group_id 或 conversation_id 至少填一个")
    group_id = payload.group_id.strip() or payload.conversation_id.strip()
    exist = s.exec(select(FgGroup).where(FgGroup.group_id == group_id)).first()
    if exist:
        raise HTTPException(400, f"群 {group_id} 已存在")
    group = FgGroup(
        group_id=group_id, conversation_id=payload.conversation_id.strip(),
        group_name=payload.group_name, account_id=payload.account_id,
        filter_config=json.dumps(payload.filter_config, ensure_ascii=False),
        use_global_filter=payload.use_global_filter,
    )
    s.add(group); s.commit(); s.refresh(group)
    return {"id": group.id, "ok": True}


@router.put("/{group_id}")
def update_group(group_id: str, payload: FanGroupIn, s: Session = Depends(get_session)):
    group = s.exec(select(FgGroup).where(FgGroup.group_id == group_id)).first()
    if not group:
        raise HTTPException(404, "群不存在")
    group.conversation_id = payload.conversation_id
    group.group_name = payload.group_name
    group.account_id = payload.account_id
    group.filter_config = json.dumps(payload.filter_config, ensure_ascii=False)
    group.use_global_filter = payload.use_global_filter
    s.add(group); s.commit()
    return {"ok": True}


@router.delete("/{group_id}")
async def delete_group(group_id: str, s: Session = Depends(get_session)):
    group = s.exec(select(FgGroup).where(FgGroup.group_id == group_id)).first()
    if not group:
        raise HTTPException(404, "群不存在")
    if group_id in fg_monitor.fan_group_manager.monitors:
        await fg_monitor.fan_group_manager.stop_group(group_id)
    s.delete(group); s.commit()
    return {"ok": True}


@router.post("/{group_id}/start")
async def start_monitor(group_id: str):
    result = await fg_monitor.fan_group_manager.start_group(group_id)
    return result


@router.post("/{group_id}/stop")
async def stop_monitor(group_id: str):
    result = await fg_monitor.fan_group_manager.stop_group(group_id)
    return result


@router.get("/status")
def monitor_status():
    return fg_monitor.fan_group_manager.get_status()


@router.get("/{group_id}/leads")
def group_leads(group_id: str, s: Session = Depends(get_session)):
    stmt = select(FgLead)
    if group_id not in ("-", "all"):
        stmt = stmt.where(FgLead.group_id == group_id)
    rows = s.exec(stmt.order_by(FgLead.id.desc()).limit(200)).all()
    return {"total": len(rows), "items": [
        {"id": r.id, "group_id": r.group_id, "user_uid": r.user_uid,
         "user_nickname": r.user_nickname, "message_text": r.message_text[:100],
         "message_type": r.message_type, "hit_keyword": r.hit_keyword,
         "status": r.status, "create_time": r.create_time}
        for r in rows
    ]}
