"""监控优化：分组管理 + 监控作品 + 手动挖掘/暂停 + 智能计划。"""
import json
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select, func

from app.db import get_session
from app.models import Group, Video, Comment, Lead, SmartPlan
from app.schemas import GroupIn, SmartPlanIn, IdsIn
from app.services import pipeline
from app.schemas import log

router = APIRouter(prefix="/api", tags=["monitor"])


# ---------- 分组 ----------
@router.get("/groups")
def list_groups(s: Session = Depends(get_session)):
    return s.exec(select(Group).order_by(Group.id)).all()


@router.post("/groups")
def create_group(g: GroupIn, s: Session = Depends(get_session)):
    row = Group(name=g.name, keywords_a=g.keywords_a, keywords_b=g.keywords_b,
                competitor_authors=g.competitor_authors)
    s.add(row); s.commit(); s.refresh(row)
    return row


@router.put("/groups/{gid}")
def update_group(gid: int, g: GroupIn, s: Session = Depends(get_session)):
    row = s.get(Group, gid)
    if not row:
        raise HTTPException(404, "分组不存在")
    row.name = g.name; row.keywords_a = g.keywords_a
    row.keywords_b = g.keywords_b; row.competitor_authors = g.competitor_authors
    s.add(row); s.commit(); return row


@router.delete("/groups/{gid}")
def delete_group(gid: int, s: Session = Depends(get_session)):
    row = s.get(Group, gid)
    if row:
        s.delete(row); s.commit()
    return {"ok": True}


# ---------- 监控作品 ----------
@router.get("/monitor/videos")
def monitor_videos(group_id: Optional[int] = None, s: Session = Depends(get_session)):
    # 监控中 + 已暂停（已暂停需可见，便于「恢复」）；已删除的不列出
    stmt = select(Video).where(Video.status.in_(["监控中", "已暂停"]))
    if group_id:
        stmt = stmt.where(Video.group_id == group_id)
    # 监控中 排在已暂停之前，再按采集时间倒序
    stmt = stmt.order_by((Video.status == "监控中").desc(), Video.collected_at.desc())
    videos = s.exec(stmt).all()
    vids = [v.id for v in videos if v.id is not None]
    # 聚合统计每个视频的评论数/线索数（避免 N+1 查询）
    cmt_counts = dict(
        s.exec(select(Comment.video_id, func.count(Comment.id))
               .where(Comment.video_id.in_(vids))
               .group_by(Comment.video_id)).all()
    ) if vids else {}
    lead_counts = dict(
        s.exec(select(Lead.video_id, func.count(Lead.id))
               .where(Lead.video_id.in_(vids))
               .group_by(Lead.video_id)).all()
    ) if vids else {}
    out = []
    for v in videos:
        out.append({
            "id": v.id, "aweme_id": v.aweme_id, "title": v.title,
            "author_nickname": v.author_nickname, "source": v.source, "status": v.status,
            "comment_count_db": cmt_counts.get(v.id, 0),
            "lead_count": lead_counts.get(v.id, 0),
            "monitor_rounds": v.monitor_rounds,
            "last_mined_at": v.last_mined_at.isoformat() if v.last_mined_at else None,
            "video_url": v.video_url, "group_id": v.group_id,
        })
    return out


@router.post("/monitor/mine/{video_id}")
async def mine(video_id: int):
    return await pipeline.mine_video(video_id)


@router.post("/monitor/pause")
def pause(payload: IdsIn, s: Session = Depends(get_session)):
    for vid in payload.ids:
        v = s.get(Video, vid)
        if v:
            v.status = "已暂停"; s.add(v)
    s.commit(); return {"updated": len(payload.ids)}


@router.post("/monitor/resume")
def resume(payload: IdsIn, s: Session = Depends(get_session)):
    for vid in payload.ids:
        v = s.get(Video, vid)
        if v:
            v.status = "监控中"; s.add(v)
    s.commit(); return {"updated": len(payload.ids)}


@router.delete("/monitor/videos/{vid}")
def delete_video(vid: int, s: Session = Depends(get_session)):
    """移出监控（软删除：status=已删除，评论/线索数据保留）。"""
    v = s.get(Video, vid)
    if v:
        v.status = "已删除"; s.add(v); s.commit()
        log(f"【监控】已移出监控：{v.title[:24] or v.aweme_id}", "info")
    return {"ok": True}


# ---------- 智能计划 ----------
@router.get("/smart-plans")
def list_plans(s: Session = Depends(get_session)):
    return s.exec(select(SmartPlan)).all()


@router.post("/smart-plans")
def create_plan(p: SmartPlanIn, s: Session = Depends(get_session)):
    row = SmartPlan(
        name=p.name, group_id=p.group_id, enabled=p.enabled,
        source_config=json.dumps(p.source_config, ensure_ascii=False),
        filter_config=json.dumps(p.filter_config, ensure_ascii=False),
        pause_rules=json.dumps(p.pause_rules, ensure_ascii=False),
        replenish_rules=json.dumps(p.replenish_rules, ensure_ascii=False),
    )
    s.add(row); s.commit(); s.refresh(row)
    return row


@router.delete("/smart-plans/{pid}")
def delete_plan(pid: int, s: Session = Depends(get_session)):
    row = s.get(SmartPlan, pid)
    if row:
        s.delete(row); s.commit()
    return {"ok": True}
