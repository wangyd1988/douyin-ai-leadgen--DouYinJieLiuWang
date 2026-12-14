"""线索管理 ⭐：列表/筛选/重新打分/状态/导出。"""
import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import update
from sqlmodel import Session, select, func

from app.db import get_session
from app.models import Lead
from app.schemas import LeadNoteIn, LeadReanalyzeIn, log
from app.services import intent_ai

router = APIRouter(prefix="/api/leads", tags=["leads"])


@router.get("")
def list_leads(level: Optional[str] = Query(default=None, max_length=20),
               group_id: Optional[int] = Query(default=None, ge=1),
               status: Optional[str] = Query(default=None, max_length=20),
               q: Optional[str] = Query(default=None, max_length=200),
               limit: int = Query(default=500, ge=1, le=1000),
               offset: int = Query(default=0, ge=0, le=1_000_000),
               paged: bool = False,
               s: Session = Depends(get_session)):
    conds = []
    if level and level != "全部":
        conds.append(Lead.intent_level == level)
    if group_id:
        conds.append(Lead.group_id == group_id)
    if status and status != "全部":
        conds.append(Lead.status == status)
    if q:
        conds.append(Lead.comment_text.contains(q) | Lead.nickname.contains(q))
    stmt = select(Lead)
    for c in conds:
        stmt = stmt.where(c)
    items = s.exec(stmt.order_by(Lead.intent_score.desc(), Lead.collected_at.desc()).offset(offset).limit(limit)).all()
    if paged:
        cstmt = select(func.count(Lead.id))
        for c in conds:
            cstmt = cstmt.where(c)
        total = s.exec(cstmt).first() or 0
        return {"total": total, "items": items}
    return items


@router.post("/reanalyze")
async def reanalyze(payload: LeadReanalyzeIn):
    """重新 AI 打分（默认对全部待处理评论；可指定 lead 的源评论）。"""
    ids = payload.ids
    if ids:
        # 重判指定 lead 的源评论
        from app.models import Comment
        from app.db import engine
        with Session(engine) as s:
            cids = [l.comment_id for l in s.exec(select(Lead).where(Lead.id.in_(ids))).all() if l and l.comment_id]
            comments = s.exec(select(Comment).where(Comment.id.in_(cids))).all() if cids else []
        scored = await asyncio.to_thread(intent_ai.score_comments, comments, None)
        # 更新现有 lead 分数
        with Session(engine) as s:
            by_cid = {c.id: r for c, r in scored}
            for ld in s.exec(select(Lead).where(Lead.id.in_(ids))).all():
                r = by_cid.get(ld.comment_id)
                if r:
                    ld.intent_score = int(r.get("intent_score", 0))
                    ld.intent_level = r.get("intent_level", ld.intent_level)
                    ld.ai_reason = r.get("reason", ld.ai_reason)
                    ld.ai_signals = json.dumps(r.get("signals", []), ensure_ascii=False)
                    ld.scored_by = r.get("scored_by", "ai")
                    s.add(ld)
            s.commit()
        return {"updated": len(ids)}
    return await asyncio.to_thread(intent_ai.score_pending, None, None)


def _get_lead_or_404(lid: int, s: Session) -> Lead:
    ld = s.get(Lead, lid)
    if ld is None:
        raise HTTPException(status_code=404, detail="线索不存在")
    return ld


@router.post("/{lid}/ignore")
def ignore(lid: int, s: Session = Depends(get_session)):
    result = s.execute(update(Lead).where(Lead.id == lid, Lead.status != "黑名单").values(status="已忽略"))
    if not result.rowcount:
        _get_lead_or_404(lid, s)
        raise HTTPException(409, "不能通过标记已忽略解除黑名单")
    s.commit()
    return {"ok": True}


@router.post("/{lid}/block")
def block(lid: int, s: Session = Depends(get_session)):
    ld = _get_lead_or_404(lid, s)
    ld.status = "黑名单"; s.add(ld); s.commit()
    return {"ok": True}


@router.post("/{lid}/note")
def note(lid: int, body: LeadNoteIn, s: Session = Depends(get_session)):
    ld = _get_lead_or_404(lid, s)
    ld.note = body.note; s.add(ld); s.commit()
    return {"ok": True}


@router.get("/export")
def export(level: Optional[str] = None, status: Optional[str] = None):
    """兼容旧路径：统一走内存流式导出（不再向 data/exports 堆积临时文件）。"""
    import io
    from fastapi.responses import StreamingResponse
    from app.services import export_service
    lvl = None if (not level or level == "全部") else level
    data = export_service.export_leads(intent_level=lvl, status=status)
    log("【导出】已生成线索 Excel（内存流式下载）", "info")
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=leads.xlsx"},
    )
