"""采集→挖评论→AI打分→线索 的一键闭环编排。真实失败自动 mock 兜底。"""
import asyncio
from datetime import datetime
from typing import Optional

from sqlmodel import Session, select

from app.config import settings
from app.db import engine
from app.models import Video, Comment
from app.schemas import log
from app.services import douyin_scraper, intent_ai


def _persist_video(v: dict, status: str, group_id: Optional[int]) -> int:
    with Session(engine) as s:
        # 按 aweme_id 去重
        exist = s.exec(select(Video).where(Video.aweme_id == v["aweme_id"])).first()
        if exist:
            return exist.id
        row = Video(
            aweme_id=v.get("aweme_id", ""), title=v.get("title", ""),
            cover=v.get("cover", ""), author_nickname=v.get("author_nickname", ""),
            author_sec_uid=v.get("author_sec_uid", ""),
            digg_count=v.get("digg_count", 0), comment_count=v.get("comment_count", 0),
            create_time=v.get("create_time", 0),
            source=v.get("source", "关键词"), collect_keyword=v.get("collect_keyword", ""),
            video_url=v.get("video_url", ""), group_id=group_id, status=status,
        )
        s.add(row); s.commit(); s.refresh(row)
        return row.id


def _persist_comments(video_id: int, comments: list[dict]) -> int:
    cnt = 0
    with Session(engine) as s:
        exist_cids = set(c.cid for c in s.exec(select(Comment).where(Comment.video_id == video_id)).all())
        for c in comments:
            if not c.get("cid") or c["cid"] in exist_cids:
                continue
            exist_cids.add(c["cid"])
            s.add(Comment(
                video_id=video_id, cid=c["cid"], text=c.get("text", ""),
                nickname=c.get("nickname", ""), sec_uid=c.get("sec_uid", ""),
                uid=c.get("uid", ""), douyin_id=c.get("douyin_id", ""),
                digg_count=c.get("digg_count", 0), ip_region=c.get("ip_region", ""),
                create_time=c.get("create_time", 0), reply_to=c.get("reply_to", ""),
            ))
            cnt += 1
        s.commit()
    return cnt


def _set_video_status(video_id: int, status: str) -> None:
    with Session(engine) as s:
        v = s.get(Video, video_id)
        if v:
            v.status = status; v.last_mined_at = datetime.now(); v.monitor_rounds += 1
            s.add(v); s.commit()


# ---------------- 三种采集（均为真实抓取，失败如实返回） ----------------
async def collect_keyword(keywords: list[str], per_count: int = 20,
                          group_id: Optional[int] = None) -> dict:
    log(f"【采集】关键词方式启动：{keywords}", "info")
    total_v = total_c = 0
    for kw in keywords:
        try:
            videos = await douyin_scraper.search_videos(kw, per_count)
        except Exception as e:
            log(f"【采集】关键词「{kw}」抓取失败：{e}", "error"); continue
        if not videos:
            log(f"【采集】关键词「{kw}」未抓到视频（搜索页可能触发验证码，请在弹出的浏览器中手动完成验证后重试）", "warn"); continue
        for v in videos:
            vid = _persist_video({**v, "source": "关键词"}, "待筛选", group_id)
            total_c += await _mine_one(vid, v["aweme_id"]); total_v += 1
    # score_pending 内部会同步调 LLM(httpx,每批20条)——必须丢到线程池，
    # 否则会在事件循环上阻塞数分钟，导致整个服务卡死(其他请求/刷新全超时)。
    score = await asyncio.to_thread(intent_ai.score_pending)
    log(f"【采集】完成：视频 {total_v}，评论 {total_c}，新增线索 {score.get('new_leads',0)}", "info")
    return {"videos": total_v, "comments": total_c, **score}


async def collect_links(urls: list[str], group_id: Optional[int] = None) -> dict:
    log(f"【采集】链接方式启动：{len(urls)} 条", "info")
    total_v = total_c = 0
    for url in urls:
        try:
            data = await douyin_scraper.scrape_video_page(url)
        except Exception as e:
            log(f"【采集】链接「{url}」抓取失败：{e}", "error"); continue
        if data and data.get("comments"):
            vid = _persist_video({**data["video"], "source": "链接"}, "待筛选", group_id)
            total_c += _persist_comments(vid, data["comments"]); total_v += 1
        else:
            log(f"【采集】链接「{url}」未取到评论", "warn")
    # score_pending 内部会同步调 LLM(httpx,每批20条)——必须丢到线程池，
    # 否则会在事件循环上阻塞数分钟，导致整个服务卡死(其他请求/刷新全超时)。
    score = await asyncio.to_thread(intent_ai.score_pending)
    return {"videos": total_v, "comments": total_c, **score}


async def collect_author(author_urls: list[str], per_count: int = 20,
                         group_id: Optional[int] = None) -> dict:
    log(f"【采集】作者方式启动：{len(author_urls)} 个作者", "info")
    total_v = total_c = 0
    for au in author_urls:
        try:
            videos = await douyin_scraper.get_author_videos(au, per_count)
        except Exception as e:
            log(f"【采集】作者「{au}」抓取失败：{e}", "error"); continue
        if not videos:
            log(f"【采集】作者「{au}」未抓到作品", "warn"); continue
        for v in videos[:per_count]:
            vid = _persist_video({**v, "source": "作者"}, "待筛选", group_id)
            total_c += await _mine_one(vid, v["aweme_id"]); total_v += 1
    # score_pending 内部会同步调 LLM(httpx,每批20条)——必须丢到线程池，
    # 否则会在事件循环上阻塞数分钟，导致整个服务卡死(其他请求/刷新全超时)。
    score = await asyncio.to_thread(intent_ai.score_pending)
    return {"videos": total_v, "comments": total_c, **score}


async def _mine_one(video_id: int, aweme_id: str, mark_status: Optional[str] = None) -> int:
    """挖一个视频的真实评论，失败返回0。
    mark_status：挖完后把视频置为该状态（监控页重挖传"监控中"以刷新轮次）；
    新采集不传则保持"待筛选"，留待筛选页人工「转入监控」。"""
    try:
        comments = await douyin_scraper.mine_comments(aweme_id, settings.max_comments_per_video)
        if comments:
            n = _persist_comments(video_id, comments)
            if mark_status:
                _set_video_status(video_id, mark_status)
            return n
    except Exception as e:
        log(f"【抓取】挖评论失败 {aweme_id}：{e}", "warn")
    if mark_status:
        _set_video_status(video_id, mark_status)
    return 0


async def mine_video(video_id: int) -> dict:
    """监控页：手动挖掘某视频的新评论并重新打分。"""
    with Session(engine) as s:
        v = s.get(Video, video_id)
        if not v:
            return {"error": "视频不存在"}
        aweme_id = v.aweme_id
    n = await _mine_one(video_id, aweme_id, "监控中")
    # score_pending 内部会同步调 LLM(httpx,每批20条)——必须丢到线程池，
    # 否则会在事件循环上阻塞数分钟，导致整个服务卡死(其他请求/刷新全超时)。
    score = await asyncio.to_thread(intent_ai.score_pending)
    return {"new_comments": n, **score}
