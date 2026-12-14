"""评论管理：全部评论留存/筛选/导出。"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import Session, select, func

from app.db import get_session
from app.models import Comment, Video
from app.schemas import log


class CompetitorIn(BaseModel):
    is_competitor: bool = True

router = APIRouter(prefix="/api/comments", tags=["comments"])


@router.get("")
def list_comments(video_id: Optional[int] = Query(default=None, ge=1),
                  q: Optional[str] = Query(default=None, max_length=200),
                  limit: int = Query(default=500, ge=1, le=1000),
                  offset: int = Query(default=0, ge=0, le=1_000_000),
                  paged: bool = False,
                  s: Session = Depends(get_session)):
    conds = []
    if video_id:
        conds.append(Comment.video_id == video_id)
    if q:
        conds.append(Comment.text.contains(q) | Comment.nickname.contains(q))
    stmt = select(Comment)
    for c in conds:
        stmt = stmt.where(c)
    rows = s.exec(stmt.order_by(Comment.collected_at.desc()).offset(offset).limit(limit)).all()
    # 附视频标题
    vids = {c.video_id for c in rows if c.video_id}
    vmap = {v.id: v.title for v in s.exec(select(Video).where(Video.id.in_(vids))).all()} if vids else {}
    items = [{**c.model_dump(), "video_title": vmap.get(c.video_id, "")} for c in rows]
    if paged:
        cstmt = select(func.count(Comment.id))
        for c in conds:
            cstmt = cstmt.where(c)
        total = s.exec(cstmt).first() or 0
        return {"total": total, "items": items}
    return items


@router.post("/{cid}/competitor")
def mark_competitor(cid: int, body: CompetitorIn, s: Session = Depends(get_session)):
    c = s.get(Comment, cid)
    if c is None:
        raise HTTPException(status_code=404, detail="评论不存在")
    c.is_competitor = body.is_competitor
    s.add(c); s.commit()
    return {"ok": True}


@router.get("/export")
def export_comments(video_id: Optional[int] = None, q: Optional[str] = None,
                    s: Session = Depends(get_session)):
    """内存流式导出评论为 Excel（不写临时文件）。"""
    import io
    import openpyxl
    from fastapi.responses import StreamingResponse
    stmt = select(Comment)
    if video_id:
        stmt = stmt.where(Comment.video_id == video_id)
    if q:
        stmt = stmt.where(Comment.text.contains(q) | Comment.nickname.contains(q))
    stmt = stmt.order_by(Comment.collected_at.desc())
    rows = s.exec(stmt).all()
    vids = {c.video_id for c in rows if c.video_id}
    vmap = {v.id: (v.title, v.author_nickname) for v in s.exec(select(Video).where(Video.id.in_(vids))).all()} if vids else {}

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "评论"
    ws.append(["评论内容", "昵称", "抖音号", "来源视频", "来源作者",
               "地区", "点赞", "同行标记", "采集时间"])
    for c in rows:
        vtitle, vauthor = vmap.get(c.video_id, ("", ""))
        ws.append([c.text, c.nickname, c.douyin_id, vtitle, vauthor, c.ip_region,
                   c.digg_count, "是" if c.is_competitor else "",
                   c.collected_at.strftime("%Y-%m-%d %H:%M") if c.collected_at else ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    log(f"【导出】已流式导出 {len(rows)} 条评论", "info")
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=comments.xlsx"},
    )
