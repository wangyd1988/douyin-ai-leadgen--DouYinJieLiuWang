"""预添加作品：三种采集方式（一键闭环到线索）。"""
from fastapi import APIRouter

from app.schemas import CollectKeywordIn, CollectLinksIn, CollectAuthorIn
from app.services import pipeline

router = APIRouter(prefix="/api/collect", tags=["collect"])


@router.post("/keyword")
async def collect_keyword(payload: CollectKeywordIn):
    return await pipeline.collect_keyword(
        payload.keywords, payload.per_count, payload.group_id,
        time_range=payload.time_range, duration=payload.duration, sort=payload.sort)


@router.post("/links")
async def collect_links(payload: CollectLinksIn):
    return await pipeline.collect_links(payload.urls, payload.group_id)


@router.post("/author")
async def collect_author(payload: CollectAuthorIn):
    return await pipeline.collect_author(
        payload.author_urls, payload.per_count, payload.group_id)
