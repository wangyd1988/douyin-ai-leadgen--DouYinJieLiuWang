"""数据导出：Excel 下载。"""
import io
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.services import export_service

router = APIRouter(prefix="/api/export", tags=["export"])


@router.get("/leads")
def export_leads(intent_level: Optional[str] = None, status: Optional[str] = None):
    """导出线索 Excel。"""
    try:
        data = export_service.export_leads(intent_level, status)
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=leads.xlsx"},
        )
    except Exception as e:
        raise HTTPException(500, f"导出失败: {e}")


@router.get("/comments")
def export_comments(video_id: Optional[int] = None):
    """导出评论 Excel。"""
    try:
        data = export_service.export_comments(video_id)
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=comments.xlsx"},
        )
    except Exception as e:
        raise HTTPException(500, f"导出失败: {e}")


@router.get("/live-leads")
def export_live_leads():
    """导出直播线索 Excel。"""
    try:
        data = export_service.export_live_leads()
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=live_leads.xlsx"},
        )
    except Exception as e:
        raise HTTPException(500, f"导出失败: {e}")


@router.get("/fg-leads")
def export_fg_leads():
    """导出粉丝群线索 Excel。"""
    try:
        data = export_service.export_fg_leads()
        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=fg_leads.xlsx"},
        )
    except Exception as e:
        raise HTTPException(500, f"导出失败: {e}")
