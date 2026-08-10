"""线索管理 ⭐：列表/筛选/重新打分/状态/导出。"""
from typing import Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlmodel import Session, select

from app.db import get_session, DATA_DIR
from app.models import Lead
from app.schemas import LeadReanalyzeIn, IdsIn
from app.services import intent_ai
from app.schemas import log

router = APIRouter(prefix="/api/leads", tags=["leads"])


@router.get("")
def list_leads(level: Optional[str] = None, group_id: Optional[int] = None,
               status: Optional[str] = None, q: Optional[str] = None,
               s: Session = Depends(get_session)):
    stmt = select(Lead)
    if level and level != "全部":
        stmt = stmt.where(Lead.intent_level == level)
    if group_id:
        stmt = stmt.where(Lead.group_id == group_id)
    if status and status != "全部":
        stmt = stmt.where(Lead.status == status)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Lead.comment_text.contains(q) | Lead.nickname.contains(q))
    stmt = stmt.order_by(Lead.intent_score.desc(), Lead.collected_at.desc())
    return s.exec(stmt).all()


@router.post("/reanalyze")
def reanalyze(payload: LeadReanalyzeIn):
    """重新 AI 打分（默认对全部待处理评论；可指定 lead 的源评论）。"""
    # 直接对未打分评论再跑一遍，或对已有线索重判
    ids = payload.ids
    use_ai = True
    if ids:
        # 重判指定 lead 的源评论
        from app.models import Comment
        from app.db import engine
        with Session(engine) as s:
            cids = [l.comment_id for l in s.exec(select(Lead).where(Lead.id.in_(ids))).all() if l]
            comments = s.exec(select(Comment).where(Comment.id.in_(cids))).all()
        scored = intent_ai.score_comments(comments, use_ai=None)
        # 更新现有 lead 分数
        from app.db import engine
        with Session(engine) as s:
            by_cid = {c.id: r for c, r in scored}
            for ld in s.exec(select(Lead).where(Lead.id.in_(ids))).all():
                r = by_cid.get(ld.comment_id)
                if r:
                    ld.intent_score = int(r.get("intent_score", 0))
                    ld.intent_level = r.get("intent_level", ld.intent_level)
                    ld.ai_reason = r.get("reason", ld.ai_reason)
                    ld.ai_signals = str(r.get("signals", []))
                    ld.scored_by = r.get("scored_by", "ai")
                    s.add(ld)
            s.commit()
        return {"updated": len(ids)}
    return intent_ai.score_pending(use_ai=None)


@router.post("/{lid}/ignore")
def ignore(lid: int, s: Session = Depends(get_session)):
    ld = s.get(Lead, lid)
    if ld: ld.status = "已忽略"; s.add(ld); s.commit()
    return {"ok": True}


@router.post("/{lid}/block")
def block(lid: int, s: Session = Depends(get_session)):
    ld = s.get(Lead, lid)
    if ld: ld.status = "黑名单"; s.add(ld); s.commit()
    return {"ok": True}


@router.post("/{lid}/note")
def note(lid: int, body: dict, s: Session = Depends(get_session)):
    ld = s.get(Lead, lid)
    if ld: ld.note = body.get("note", ""); s.add(ld); s.commit()
    return {"ok": True}


@router.get("/export")
def export(level: Optional[str] = None, s: Session = Depends(get_session)):
    import openpyxl
    stmt = select(Lead)
    if level and level != "全部":
        stmt = stmt.where(Lead.intent_level == level)
    stmt = stmt.order_by(Lead.intent_score.desc())
    leads = s.exec(stmt).all()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "意向线索"
    ws.append(["昵称", "抖音号", "意向分", "意向等级", "AI理由", "评论内容",
               "来源视频", "来源作者", "地区", "状态", "采集时间"])
    for ld in leads:
        ws.append([ld.nickname, ld.douyin_id, ld.intent_score, ld.intent_level,
                   ld.ai_reason, ld.comment_text, ld.source_video_title,
                   ld.source_author, ld.ip_region, ld.status,
                   ld.collected_at.strftime("%Y-%m-%d %H:%M") if ld.collected_at else ""])
    path = DATA_DIR / "exports" / f"线索_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    log(f"【导出】已导出 {len(leads)} 条线索 → {path.name}", "info")
    return FileResponse(path, filename=path.name)
