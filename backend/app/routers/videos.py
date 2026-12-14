"""筛选作品。"""
from typing import Optional
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, Query
from sqlmodel import Session, select, func

from app.db import get_session
from app.models import Video
from app.schemas import VideoFilterIn, IdsIn

router = APIRouter(prefix="/api/videos", tags=["videos"])


@router.get("")
def list_videos(status: Optional[str] = Query(default=None, max_length=20),
                group_id: Optional[int] = Query(default=None, ge=1),
                limit: int = Query(default=500, ge=1, le=1000),
                offset: int = Query(default=0, ge=0, le=1_000_000),
                paged: bool = False,
                s: Session = Depends(get_session)):
    conds = []
    if status:
        conds.append(Video.status == status)
    if group_id:
        conds.append(Video.group_id == group_id)
    stmt = select(Video)
    for c in conds:
        stmt = stmt.where(c)
    items = s.exec(stmt.order_by(Video.collected_at.desc()).offset(offset).limit(limit)).all()
    if paged:
        cstmt = select(func.count(Video.id))
        for c in conds:
            cstmt = cstmt.where(c)
        total = s.exec(cstmt).first() or 0
        return {"total": total, "items": items}
    return items


@router.post("/filter")
def filter_videos(f: VideoFilterIn, s: Session = Depends(get_session)):
    stmt = select(Video).where(Video.status == "待筛选")
    if f.title_kw:
        stmt = stmt.where(Video.title.contains(f.title_kw))
    if f.author_kw:
        stmt = stmt.where(Video.author_nickname.contains(f.author_kw))
    if f.min_digg is not None:
        stmt = stmt.where(Video.digg_count >= f.min_digg)
    if f.min_comment is not None:
        stmt = stmt.where(Video.comment_count >= f.min_comment)
    if f.days:
        cutoff = int((datetime.now() - timedelta(days=f.days)).timestamp())
        stmt = stmt.where(Video.create_time >= cutoff)
    return s.exec(stmt).all()


@router.post("/to-monitor")
def to_monitor(payload: IdsIn, s: Session = Depends(get_session)):
    for vid in payload.ids:
        v = s.get(Video, vid)
        if v:
            v.status = "监控中"; s.add(v)
    s.commit()
    return {"updated": len(payload.ids)}


@router.delete("/{vid}")
def delete_video(vid: int, s: Session = Depends(get_session)):
    v = s.get(Video, vid)
    if v:
        s.delete(v); s.commit()
    return {"ok": True}
