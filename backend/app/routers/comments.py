"""评论管理：全部评论留存/筛选/导出。"""
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlmodel import Session, select

from app.db import get_session, DATA_DIR
from app.models import Comment, Video
from app.schemas import log

router = APIRouter(prefix="/api/comments", tags=["comments"])


@router.get("")
def list_comments(video_id: Optional[int] = None, q: Optional[str] = None,
                  limit: int = 500, s: Session = Depends(get_session)):
    stmt = select(Comment)
    if video_id:
        stmt = stmt.where(Comment.video_id == video_id)
    if q:
        stmt = stmt.where(Comment.text.contains(q) | Comment.nickname.contains(q))
    stmt = stmt.order_by(Comment.collected_at.desc()).limit(limit)
    rows = s.exec(stmt).all()
    # 附视频标题
    vmap = {v.id: v.title for v in s.exec(select(Video)).all()}
    return [{**c.dict(), "video_title": vmap.get(c.video_id, "")} for c in rows]


@router.post("/{cid}/competitor")
def mark_competitor(cid: int, body: dict, s: Session = Depends(get_session)):
    c = s.get(Comment, cid)
    if c:
        c.is_competitor = body.get("is_competitor", True)
        s.add(c); s.commit()
    return {"ok": True}


@router.get("/export")
def export_comments(video_id: Optional[int] = None, q: Optional[str] = None,
                    s: Session = Depends(get_session)):
    """导出评论为 Excel（可按视频/关键词过滤，与列表筛选一致）。"""
    import openpyxl
    stmt = select(Comment)
    if video_id:
        stmt = stmt.where(Comment.video_id == video_id)
    if q:
        stmt = stmt.where(Comment.text.contains(q) | Comment.nickname.contains(q))
    stmt = stmt.order_by(Comment.collected_at.desc())
    rows = s.exec(stmt).all()
    # 视频标题 + 作者一并带出
    vmap = {v.id: (v.title, v.author_nickname) for v in s.exec(select(Video)).all()}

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
    path = DATA_DIR / "exports" / f"评论_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    log(f"【导出】已导出 {len(rows)} 条评论 → {path.name}", "info")
    return FileResponse(path, filename=path.name)
