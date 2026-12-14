"""自动回复规则管理：CRUD + 测试匹配。"""
from typing import Optional
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.db import get_session
from app.models import AutoReplyRule

router = APIRouter(prefix="/api/auto-reply", tags=["auto-reply"])


class RuleIn(BaseModel):
    name: str
    match_type: str = "关键词"         # 关键词/正则
    keywords: list[str] = []
    reply_content: str = ""
    reply_card_id: Optional[int] = None
    enabled: bool = True
    priority: int = 0


class TestMatchIn(BaseModel):
    text: str


def _rule_dict(r: AutoReplyRule) -> dict:
    import json
    return {
        "id": r.id, "name": r.name, "match_type": r.match_type,
        "keywords": json.loads(r.keywords or "[]"),
        "reply_content": r.reply_content,
        "reply_card_id": r.reply_card_id,
        "enabled": r.enabled, "priority": r.priority,
        "hit_count": r.hit_count, "last_hit_at": r.last_hit_at,
        "created_at": r.created_at,
    }


@router.get("")
def list_rules(s: Session = Depends(get_session)):
    rows = s.exec(select(AutoReplyRule).order_by(
        AutoReplyRule.priority.desc(), AutoReplyRule.id.asc())).all()
    return {"total": len(rows), "items": [_rule_dict(r) for r in rows]}


@router.post("")
def add_rule(payload: RuleIn, s: Session = Depends(get_session)):
    if not payload.name.strip():
        raise HTTPException(400, "规则名称不能为空")
    import json
    rule = AutoReplyRule(
        name=payload.name, match_type=payload.match_type,
        keywords=json.dumps(payload.keywords, ensure_ascii=False),
        reply_content=payload.reply_content,
        reply_card_id=payload.reply_card_id or None,
        enabled=payload.enabled, priority=payload.priority)
    s.add(rule); s.commit(); s.refresh(rule)
    return {"id": rule.id, "ok": True}


@router.put("/{rule_id}")
def update_rule(rule_id: int, payload: RuleIn, s: Session = Depends(get_session)):
    rule = s.get(AutoReplyRule, rule_id)
    if not rule:
        raise HTTPException(404, "规则不存在")
    import json
    rule.name = payload.name
    rule.match_type = payload.match_type
    rule.keywords = json.dumps(payload.keywords, ensure_ascii=False)
    rule.reply_content = payload.reply_content
    rule.reply_card_id = payload.reply_card_id or None
    rule.enabled = payload.enabled
    rule.priority = payload.priority
    s.add(rule); s.commit()
    return {"ok": True}


@router.delete("/{rule_id}")
def delete_rule(rule_id: int, s: Session = Depends(get_session)):
    rule = s.get(AutoReplyRule, rule_id)
    if not rule:
        raise HTTPException(404, "规则不存在")
    s.delete(rule); s.commit()
    return {"ok": True}


@router.post("/test")
def test_match(payload: TestMatchIn):
    """测试文本是否命中某条规则。"""
    from app.services import auto_reply
    rule = auto_reply.find_reply(payload.text)
    if rule:
        import json
        return {
            "matched": True,
            "rule_name": rule.name,
            "reply_content": rule.reply_content,
            "keywords": json.loads(rule.keywords or "[]"),
        }
    return {"matched": False}


@router.get("/status")
def polling_status():
    from app.services import auto_reply
    return {"running": auto_reply.is_polling()}


@router.post("/start")
async def start_polling():
    from app.services import auto_reply
    return auto_reply.ensure_polling_started()


@router.post("/stop")
def stop_polling():
    from app.services import auto_reply
    auto_reply.stop_message_polling()
    return {"ok": True, "running": False}
