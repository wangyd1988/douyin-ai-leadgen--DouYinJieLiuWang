"""广播（群发）计划管理：CRUD + 启动/暂停 + 进度查询。"""
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import update
from sqlmodel import Session, select

from app.db import get_session
from app.models import BroadcastPlan, BroadcastLog, Account
from app.services import broadcast_engine

router = APIRouter(prefix="/api/broadcast", tags=["broadcast"])


class PlanIn(BaseModel):
    name: str
    account_ids: list[int] = []
    target_type: str = "线索"            # 线索/手动输入
    target_filter: dict = {}
    target_uids: list[str] = []
    message_template: str = ""
    card_id: Optional[int] = None
    interval_min: int = 30
    interval_max: int = 60
    daily_limit: int = 100


def _plan_dict(p: BroadcastPlan) -> dict:
    return {
        "id": p.id, "name": p.name,
        "account_ids": json.loads(p.account_ids or "[]"),
        "target_type": p.target_type,
        "target_filter": json.loads(p.target_filter or "{}"),
        "target_uids": json.loads(p.target_uids or "[]"),
        "message_template": p.message_template,
        "card_id": p.card_id,
        "interval_min": p.interval_min, "interval_max": p.interval_max,
        "daily_limit": p.daily_limit,
        "total_sent": p.total_sent, "total_success": p.total_success,
        "total_fail": p.total_fail,
        "status": p.status, "last_run_at": p.last_run_at,
        "created_at": p.created_at,
    }


@router.get("/accounts")
def list_broadcast_accounts(s: Session = Depends(get_session)):
    """获取可用账号列表（供计划选择）。"""
    rows = s.exec(select(Account).where(Account.status == "正常")).all()
    return {"total": len(rows), "items": [
        {"id": a.id, "nickname": a.nickname, "uid": a.uid}
        for a in rows
    ]}


@router.get("")
def list_plans(s: Session = Depends(get_session)):
    rows = s.exec(select(BroadcastPlan).order_by(BroadcastPlan.id.desc())).all()
    return {"total": len(rows), "items": [_plan_dict(p) for p in rows]}


@router.post("")
def add_plan(payload: PlanIn, s: Session = Depends(get_session)):
    if not payload.name.strip():
        raise HTTPException(400, "计划名称不能为空")
    if not payload.message_template.strip():
        raise HTTPException(400, "话术模板不能为空")
    iv_min = max(1, payload.interval_min)
    iv_max = max(iv_min, payload.interval_max)
    plan = BroadcastPlan(
        name=payload.name,
        account_ids=json.dumps(payload.account_ids),
        target_type=payload.target_type,
        target_filter=json.dumps(payload.target_filter, ensure_ascii=False),
        target_uids=json.dumps(payload.target_uids, ensure_ascii=False),
        message_template=payload.message_template,
        card_id=payload.card_id or None,
        interval_min=iv_min,
        interval_max=iv_max,
        daily_limit=max(1, payload.daily_limit),
    )
    s.add(plan); s.commit(); s.refresh(plan)
    return {"id": plan.id, "ok": True}


@router.put("/{plan_id}")
def update_plan(plan_id: int, payload: PlanIn, s: Session = Depends(get_session)):
    plan = s.get(BroadcastPlan, plan_id)
    if not plan:
        raise HTTPException(404, "计划不存在")
    iv_min = max(1, payload.interval_min)
    iv_max = max(iv_min, payload.interval_max)
    plan.name = payload.name
    plan.account_ids = json.dumps(payload.account_ids)
    plan.target_type = payload.target_type
    plan.target_filter = json.dumps(payload.target_filter, ensure_ascii=False)
    plan.target_uids = json.dumps(payload.target_uids, ensure_ascii=False)
    plan.message_template = payload.message_template
    plan.card_id = payload.card_id or None
    plan.interval_min = iv_min
    plan.interval_max = iv_max
    plan.daily_limit = max(1, payload.daily_limit)
    s.add(plan); s.commit()
    return {"ok": True}


@router.delete("/{plan_id}")
def delete_plan(plan_id: int, s: Session = Depends(get_session)):
    plan = s.get(BroadcastPlan, plan_id)
    if not plan:
        raise HTTPException(404, "计划不存在")
    broadcast_engine.pause_plan(plan_id)
    if broadcast_engine.is_running(plan_id):
        raise HTTPException(409, "计划正在停止，任务退出后才能删除")
    # SQLite 可能复用计划主键。仅解除关联，保留审计、去重和配额依据。
    s.execute(update(BroadcastLog).where(BroadcastLog.plan_id == plan_id).values(plan_id=None))
    s.delete(plan); s.commit()
    return {"ok": True}


@router.post("/{plan_id}/start")
async def start_plan(plan_id: int, s: Session = Depends(get_session)):
    plan = s.get(BroadcastPlan, plan_id)
    if not plan:
        raise HTTPException(404, "计划不存在")
    return await broadcast_engine.start_plan(plan_id)


@router.post("/{plan_id}/pause")
def pause_plan(plan_id: int, s: Session = Depends(get_session)):
    plan = s.get(BroadcastPlan, plan_id)
    if not plan:
        raise HTTPException(404, "计划不存在")
    return broadcast_engine.pause_plan(plan_id)


@router.get("/{plan_id}/progress")
def plan_progress(plan_id: int):
    return broadcast_engine.get_plan_progress(plan_id)


@router.get("/{plan_id}/logs")
def plan_logs(plan_id: int, s: Session = Depends(get_session)):
    rows = s.exec(select(BroadcastLog).where(
        BroadcastLog.plan_id == plan_id).order_by(
        BroadcastLog.id.desc()).limit(200)).all()
    return {"total": len(rows), "items": [
        {"id": lg.id, "target_uid": lg.target_uid,
         "target_nickname": lg.target_nickname,
         "message": lg.message[:100],
         "status": lg.status, "error": lg.error,
         "sent_at": lg.sent_at}
        for lg in rows
    ]}
