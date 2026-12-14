"""数据导出：线索/评论/直播线索/粉丝群线索 → Excel。"""
import io
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from sqlmodel import Session, select

from app.db import engine
from app.models import Lead, Comment, LiveLead, FgLead


def _style_header(ws, headers: list):
    """给表头加样式。"""
    fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    font = Font(color="FFFFFF", bold=True, size=11)
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = fill
        cell.font = font
    # 列宽
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = 20


def export_leads(intent_level: Optional[str] = None, status: Optional[str] = None) -> bytes:
    """导出线索到 Excel（附推荐参考话术列，便于人工复制合规跟进）。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "线索"

    headers = ["ID", "昵称", "抖音号", "评论内容", "意向等级", "意向分数", "AI理由",
               "推荐参考话术(人工用)", "IP属地", "状态", "备注", "采集时间"]
    _style_header(ws, headers)

    with Session(engine) as s:
        from app.models import SystemSetting
        from app.config import settings as cfg
        row = s.exec(select(SystemSetting).where(SystemSetting.key == "dm_template")).first()
        dm_tpl = (row.value if row and row.value else cfg.default_dm_template)

        query = select(Lead)
        if intent_level:
            query = query.where(Lead.intent_level == intent_level)
        if status:
            query = query.where(Lead.status == status)
        leads = s.exec(query.order_by(Lead.intent_score.desc())).all()
        for row_idx, ld in enumerate(leads, 2):
            draft = dm_tpl.replace("{nickname}", ld.nickname or "您")
            ws.cell(row=row_idx, column=1, value=ld.id)
            ws.cell(row=row_idx, column=2, value=ld.nickname)
            ws.cell(row=row_idx, column=3, value=ld.douyin_id)
            ws.cell(row=row_idx, column=4, value=ld.comment_text[:200])
            ws.cell(row=row_idx, column=5, value=ld.intent_level)
            ws.cell(row=row_idx, column=6, value=ld.intent_score)
            ws.cell(row=row_idx, column=7, value=ld.ai_reason[:100])
            ws.cell(row=row_idx, column=8, value=draft[:200])
            ws.cell(row=row_idx, column=9, value=ld.ip_region)
            ws.cell(row=row_idx, column=10, value=ld.status)
            ws.cell(row=row_idx, column=11, value=ld.note)
            ws.cell(row=row_idx, column=12, value=str(ld.collected_at))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_comments(video_id: Optional[int] = None) -> bytes:
    """导出评论到 Excel。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "评论"

    headers = ["ID", "昵称", "评论内容", "点赞数", "IP属地", "评论时间"]
    _style_header(ws, headers)

    with Session(engine) as s:
        query = select(Comment)
        if video_id:
            query = query.where(Comment.video_id == video_id)
        comments = s.exec(query.order_by(Comment.id.desc())).all()
        for row_idx, c in enumerate(comments, 2):
            ws.cell(row=row_idx, column=1, value=c.id)
            ws.cell(row=row_idx, column=2, value=c.nickname)
            ws.cell(row=row_idx, column=3, value=c.text[:200])
            ws.cell(row=row_idx, column=4, value=c.digg_count)
            ws.cell(row=row_idx, column=5, value=c.ip_region)
            ws.cell(row=row_idx, column=6, value=str(c.create_time))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_live_leads() -> bytes:
    """导出直播线索到 Excel。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "直播线索"

    headers = ["ID", "直播间", "用户昵称", "用户UID", "消息内容", "消息类型", "命中关键词", "状态", "时间"]
    _style_header(ws, headers)

    with Session(engine) as s:
        leads = s.exec(select(LiveLead).order_by(LiveLead.id.desc())).all()
        for row_idx, ld in enumerate(leads, 2):
            ws.cell(row=row_idx, column=1, value=ld.id)
            ws.cell(row=row_idx, column=2, value=ld.anchor_name)
            ws.cell(row=row_idx, column=3, value=ld.user_nickname)
            ws.cell(row=row_idx, column=4, value=ld.user_uid)
            ws.cell(row=row_idx, column=5, value=ld.message[:200])
            ws.cell(row=row_idx, column=6, value=ld.message_type)
            ws.cell(row=row_idx, column=7, value=ld.hit_keyword)
            ws.cell(row=row_idx, column=8, value=ld.status)
            ws.cell(row=row_idx, column=9, value=str(ld.create_time))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_fg_leads() -> bytes:
    """导出粉丝群线索到 Excel。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "粉丝群线索"

    headers = ["ID", "群ID", "用户昵称", "用户UID", "消息内容", "命中关键词", "状态", "时间"]
    _style_header(ws, headers)

    with Session(engine) as s:
        leads = s.exec(select(FgLead).order_by(FgLead.id.desc())).all()
        for row_idx, ld in enumerate(leads, 2):
            ws.cell(row=row_idx, column=1, value=ld.id)
            ws.cell(row=row_idx, column=2, value=ld.group_id)
            ws.cell(row=row_idx, column=3, value=ld.user_nickname)
            ws.cell(row=row_idx, column=4, value=ld.user_uid)
            ws.cell(row=row_idx, column=5, value=ld.message_text[:200])
            ws.cell(row=row_idx, column=6, value=ld.hit_keyword)
            ws.cell(row=row_idx, column=7, value=ld.status)
            ws.cell(row=row_idx, column=8, value=str(ld.create_time))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
