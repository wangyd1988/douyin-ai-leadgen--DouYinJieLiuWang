"""私信触达：预览 + 真发 + 记录。"""
from typing import Optional
from fastapi import APIRouter, Depends
from sqlmodel import Session, select

from app.db import get_session
from app.models import DMLog
from app.schemas import DMSendIn, DMPreviewIn
from app.services import dm_sender, dm_api

router = APIRouter(prefix="/api/dm", tags=["dm"])


@router.post("/preview")
def preview(payload: DMPreviewIn):
    return dm_sender.preview_dm(payload.lead_ids, payload.template)


@router.post("/send")
async def send(payload: DMSendIn):
    return await dm_sender.send_dm(payload.lead_ids, payload.template,
                                   payload.confirm, payload.messages)


@router.get("/logs")
def logs(limit: int = 100, s: Session = Depends(get_session)):
    rows = s.exec(select(DMLog).order_by(DMLog.sent_at.desc()).limit(limit)).all()
    return rows


@router.get("/template-status")
def template_status():
    """私信模板就绪状态：has_create/has_send/ready/captured_at/days_old/my_uid。
    前端据此提示「模板就绪」或「需重跑 capture_dm_template.py 抓取」。"""
    return dm_api.template_status()
