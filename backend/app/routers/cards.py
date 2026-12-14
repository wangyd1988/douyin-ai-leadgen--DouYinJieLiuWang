"""卡片管理：私信图文卡片 CRUD。"""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.db import get_session
from app.models import DMCard

router = APIRouter(prefix="/api/cards", tags=["cards"])


class CardIn(BaseModel):
    title: str = ""
    desc: str = ""
    cover_url: str = ""
    link_url: str = ""


@router.get("")
def list_cards(s: Session = Depends(get_session)):
    rows = s.exec(select(DMCard).order_by(DMCard.updated_at.desc())).all()
    return {"total": len(rows), "items": [
        {"id": r.id, "title": r.title, "desc": r.desc,
         "cover_url": r.cover_url, "link_url": r.link_url,
         "created_at": r.created_at, "updated_at": r.updated_at}
        for r in rows
    ]}


@router.post("")
def create_card(payload: CardIn, s: Session = Depends(get_session)):
    if not payload.title.strip():
        raise HTTPException(400, "卡片标题不能为空")
    card = DMCard(title=payload.title, desc=payload.desc,
                  cover_url=payload.cover_url, link_url=payload.link_url)
    s.add(card); s.commit(); s.refresh(card)
    return {"id": card.id, "ok": True}


@router.put("/{card_id}")
def update_card(card_id: int, payload: CardIn, s: Session = Depends(get_session)):
    card = s.get(DMCard, card_id)
    if not card:
        raise HTTPException(404, "卡片不存在")
    card.title = payload.title
    card.desc = payload.desc
    card.cover_url = payload.cover_url
    card.link_url = payload.link_url
    card.updated_at = datetime.now(timezone.utc)
    s.add(card); s.commit()
    return {"ok": True}


@router.delete("/{card_id}")
def delete_card(card_id: int, s: Session = Depends(get_session)):
    card = s.get(DMCard, card_id)
    if not card:
        raise HTTPException(404, "卡片不存在")
    s.delete(card); s.commit()
    return {"ok": True}
