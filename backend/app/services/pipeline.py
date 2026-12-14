"""采集→挖评论→AI打分→线索 的一键闭环编排。真实失败自动 mock 兜底。"""
import asyncio
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from app.config import settings
from app.db import engine
from app.models import Video, Comment, SystemSetting
from app.schemas import log
from app.services import douyin_scraper, intent_ai


def _mine_opts(is_more: bool = False) -> tuple[int, bool, bool]:
    """从系统设置读取挖掘条数 / 二级评论 / 评论去重开关。"""
    with Session(engine) as s:
        rows = {r.key: r.value for r in s.exec(select(SystemSetting)).all()}
    key = "mine_more_count" if is_more else "mine_first_count"
    try:
        max_c = int(rows.get(key) or settings.max_comments_per_video)
    except ValueError:
        max_c = settings.max_comments_per_video
    reply_l2 = str(rows.get("reply_level2", "0")).lower() in ("1", "true", "yes")
    dedup_c = str(rows.get("dedup_comment", "1")).lower() in ("1", "true", "yes")
    return max(1, max_c), reply_l2, dedup_c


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


def _persist_comments(video_id: int, comments: list[dict], dedup: bool = True) -> int:
    cnt = 0
    with Session(engine) as s:
        exist_cids = set(
            s.exec(select(Comment.cid).where(Comment.video_id == video_id)).all()
        ) if dedup else set()
        for c in comments:
            if not c.get("cid") or (dedup and c["cid"] in exist_cids):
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
            v.status = status; v.last_mined_at = datetime.now(timezone.utc); v.monitor_rounds += 1
            s.add(v); s.commit()


_collect_lock = asyncio.Lock()


def _busy_result() -> dict:
    msg = "已有采集任务正在运行中，请等待当前任务完成后再试（防止并发翻倍请求触发风控）"
    log(f"【采集·护栏】{msg}", "warn")
    return {"videos": 0, "comments": 0, "scored": 0, "new_leads": 0, "high": 0, "mid": 0,
            "busy": True, "circuit_broken": False, "stop_reason": msg}


async def _polite_sleep() -> None:
    from app.services import safety_guard
    delay = safety_guard.random_scrape_delay()
    if delay > 0:
        await asyncio.sleep(delay)


def _mid_run_guard(stage: str = "采集") -> Optional[str]:
    """批处理中途安全复核：熔断冷却 / 作息边界 / 全局单日采集硬上限。命中则返回停止原因。"""
    from app.services import safety_guard
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        return f"运行中途触发熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），停止剩余{stage}"
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        return f"{hours_msg}，停止剩余{stage}"
    ok_q, q_used, q_cap = safety_guard.check_daily_scrape_quota()
    if not ok_q:
        return f"达到全局单日采集硬上限（{q_used}/{q_cap}），停止剩余{stage}"
    return None


def _preflight_scrape() -> Optional[dict]:
    """采集前安全预检：检查熔断冷却期、作息时段与全局单日采集硬上限。"""
    from app.services import safety_guard
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        msg = f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟，原因：{cd['reason']}），暂不执行采集"
        log(f"【采集·护栏】{msg}", "warn")
        return {"videos": 0, "comments": 0, "scored": 0, "new_leads": 0, "high": 0, "mid": 0,
                "circuit_broken": True, "cooldown_active": True, "stop_reason": msg}
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        log(f"【采集·护栏】{hours_msg}", "warn")
        return {"videos": 0, "comments": 0, "scored": 0, "new_leads": 0, "high": 0, "mid": 0,
                "circuit_broken": True, "outside_active_hours": True, "stop_reason": hours_msg}
    ok, used, cap = safety_guard.check_daily_scrape_quota()
    if not ok:
        msg = f"已达到全局单日采集硬上限（{used}/{cap} 个作品），今日停止新增采集"
        log(f"【采集·护栏】{msg}", "warn")
        return {"videos": 0, "comments": 0, "scored": 0, "new_leads": 0, "high": 0, "mid": 0,
                "circuit_broken": True, "quota_exceeded": True, "stop_reason": msg}
    return None


# ---------------- 三种采集（带冷却锁、日上限、礼貌间隔与遇风控熔断保护） ----------------
async def collect_keyword(keywords: list[str], per_count: int = 10,
                          group_id: Optional[int] = None,
                          time_range: str = "不限", duration: str = "不限",
                          sort: str = "综合排序") -> dict:
    if _collect_lock.locked():
        return _busy_result()
    async with _collect_lock:
        return await _collect_keyword_impl(keywords, per_count, group_id, time_range, duration, sort)


async def _collect_keyword_impl(keywords: list[str], per_count: int = 10,
                                group_id: Optional[int] = None,
                                time_range: str = "不限", duration: str = "不限",
                                sort: str = "综合排序") -> dict:
    from app.services import safety_guard
    blocked = _preflight_scrape()
    if blocked:
        return blocked
    gcfg = safety_guard.get_guard_config()
    max_kw = gcfg["max_keywords_per_run"]
    max_per = gcfg["max_videos_per_keyword"]
    clipped_kw = len(keywords) > max_kw
    keywords = keywords[:max_kw]
    per_count = min(max(1, per_count), max_per)
    if clipped_kw:
        log(f"【采集·护栏】单次关键词数已按护栏截断为前 {max_kw} 个，避免突发高频搜索", "warn")
    log(f"【采集】关键词方式启动：{keywords}（每词上限 {per_count}）", "info")
    total_v = total_c = 0
    circuit_broken = False
    stop_reason = ""
    for kw_idx, kw in enumerate(keywords):
        if circuit_broken:
            break
        guard_msg = _mid_run_guard("采集")
        if guard_msg:
            stop_reason = guard_msg
            log(f"【采集·护栏】{stop_reason}", "warn")
            circuit_broken = True
            break
        try:
            videos = await douyin_scraper.search_videos(
                kw, per_count, time_range=time_range, duration=duration, sort=sort,
            )
        except safety_guard.RiskControlTripped as e:
            stop_reason = safety_guard.trip_circuit_breaker("关键词采集", str(e))
            circuit_broken = True
            break
        except Exception as e:
            if safety_guard.is_circuit_breaker_enabled() and safety_guard.detect_risk_signal(str(e)):
                stop_reason = safety_guard.trip_circuit_breaker("关键词采集", str(e))
                circuit_broken = True
                break
            log(f"【采集】关键词「{kw}」抓取失败：{e}", "error"); continue
        if not videos:
            log(f"【采集】关键词「{kw}」未抓到视频（搜索页可能触发验证码，请在弹出的浏览器中手动完成验证后重试）", "warn"); continue
        for idx, v in enumerate(videos):
            guard_msg = _mid_run_guard("采集")
            if guard_msg:
                stop_reason = guard_msg
                log(f"【采集·护栏】{stop_reason}", "warn")
                circuit_broken = True
                break
            vid = _persist_video({**v, "source": "关键词"}, "待筛选", group_id)
            try:
                total_c += await _mine_one(vid, v["aweme_id"]); total_v += 1
            except safety_guard.RiskControlTripped as e:
                stop_reason = safety_guard.trip_circuit_breaker("评论挖掘", str(e))
                circuit_broken = True
                break
            if idx < len(videos) - 1:
                await _polite_sleep()
        if not circuit_broken and kw_idx < len(keywords) - 1:
            await _polite_sleep()
    # score_pending 内部会同步调 LLM(httpx,每批20条)——必须丢到线程池，
    # 否则会在事件循环上阻塞数分钟，导致整个服务卡死(其他请求/刷新全超时)。
    score = await asyncio.to_thread(intent_ai.score_pending)
    log(f"【采集】完成：视频 {total_v}，评论 {total_c}，新增线索 {score.get('new_leads',0)}", "info")
    return {"videos": total_v, "comments": total_c, "circuit_broken": circuit_broken,
            "stop_reason": stop_reason, "keywords_clipped": clipped_kw, **score}


async def collect_links(urls: list[str], group_id: Optional[int] = None) -> dict:
    if _collect_lock.locked():
        return _busy_result()
    async with _collect_lock:
        return await _collect_links_impl(urls, group_id)


async def _collect_links_impl(urls: list[str], group_id: Optional[int] = None) -> dict:
    from app.services import safety_guard
    blocked = _preflight_scrape()
    if blocked:
        return blocked
    max_links = safety_guard.get_guard_config()["max_links_per_run"]
    links_clipped = len(urls) > max_links
    urls = urls[:max_links]
    if links_clipped:
        log(f"【采集·护栏】单次链接数已按护栏截断为前 {max_links} 条", "warn")
    log(f"【采集】链接方式启动：{len(urls)} 条", "info")
    total_v = total_c = 0
    circuit_broken = False
    stop_reason = ""
    for idx, url in enumerate(urls):
        guard_msg = _mid_run_guard("链接采集")
        if guard_msg:
            stop_reason = guard_msg
            log(f"【采集·护栏】{stop_reason}", "warn")
            circuit_broken = True
            break
        try:
            data = await douyin_scraper.scrape_video_page(url)
        except safety_guard.RiskControlTripped as e:
            stop_reason = safety_guard.trip_circuit_breaker("链接采集", str(e))
            circuit_broken = True
            break
        except Exception as e:
            if safety_guard.is_circuit_breaker_enabled() and safety_guard.detect_risk_signal(str(e)):
                stop_reason = safety_guard.trip_circuit_breaker("链接采集", str(e))
                circuit_broken = True
                break
            log(f"【采集】链接「{url}」抓取失败：{e}", "error"); continue
        if data and data.get("comments"):
            vid = _persist_video({**data["video"], "source": "链接"}, "待筛选", group_id)
            total_c += _persist_comments(vid, data["comments"]); total_v += 1
        else:
            log(f"【采集】链接「{url}」未取到评论", "warn")
        if idx < len(urls) - 1:
            await _polite_sleep()
    score = await asyncio.to_thread(intent_ai.score_pending)
    return {"videos": total_v, "comments": total_c, "circuit_broken": circuit_broken,
            "stop_reason": stop_reason, "links_clipped": links_clipped, **score}


async def collect_author(author_urls: list[str], per_count: int = 10,
                         group_id: Optional[int] = None) -> dict:
    if _collect_lock.locked():
        return _busy_result()
    async with _collect_lock:
        return await _collect_author_impl(author_urls, per_count, group_id)


async def _collect_author_impl(author_urls: list[str], per_count: int = 10,
                               group_id: Optional[int] = None) -> dict:
    from app.services import safety_guard
    blocked = _preflight_scrape()
    if blocked:
        return blocked
    gcfg = safety_guard.get_guard_config()
    max_au = gcfg["max_keywords_per_run"]
    max_per = gcfg["max_videos_per_keyword"]
    authors_clipped = len(author_urls) > max_au
    author_urls = author_urls[:max_au]
    per_count = min(max(1, per_count), max_per)
    if authors_clipped:
        log(f"【采集·护栏】单次作者数已按护栏截断为前 {max_au} 个", "warn")
    log(f"【采集】作者方式启动：{len(author_urls)} 个作者（每人上限 {per_count}）", "info")
    total_v = total_c = 0
    circuit_broken = False
    stop_reason = ""
    for au_idx, au in enumerate(author_urls):
        if circuit_broken:
            break
        guard_msg = _mid_run_guard("作者采集")
        if guard_msg:
            stop_reason = guard_msg
            log(f"【采集·护栏】{stop_reason}", "warn")
            circuit_broken = True
            break
        try:
            videos = await douyin_scraper.get_author_videos(au, per_count)
        except safety_guard.RiskControlTripped as e:
            stop_reason = safety_guard.trip_circuit_breaker("作者采集", str(e))
            circuit_broken = True
            break
        except Exception as e:
            if safety_guard.is_circuit_breaker_enabled() and safety_guard.detect_risk_signal(str(e)):
                stop_reason = safety_guard.trip_circuit_breaker("作者采集", str(e))
                circuit_broken = True
                break
            log(f"【采集】作者「{au}」抓取失败：{e}", "error"); continue
        if not videos:
            log(f"【采集】作者「{au}」未抓到作品", "warn"); continue
        batch = videos[:per_count]
        for idx, v in enumerate(batch):
            guard_msg = _mid_run_guard("作品挖掘")
            if guard_msg:
                stop_reason = guard_msg
                log(f"【采集·护栏】{stop_reason}", "warn")
                circuit_broken = True
                break
            vid = _persist_video({**v, "source": "作者"}, "待筛选", group_id)
            try:
                total_c += await _mine_one(vid, v["aweme_id"]); total_v += 1
            except safety_guard.RiskControlTripped as e:
                stop_reason = safety_guard.trip_circuit_breaker("评论挖掘", str(e))
                circuit_broken = True
                break
            if idx < len(batch) - 1:
                await _polite_sleep()
        if not circuit_broken and au_idx < len(author_urls) - 1:
            await _polite_sleep()
    score = await asyncio.to_thread(intent_ai.score_pending)
    return {"videos": total_v, "comments": total_c, "circuit_broken": circuit_broken,
            "stop_reason": stop_reason, "authors_clipped": authors_clipped, **score}


async def _mine_one(video_id: int, aweme_id: str, mark_status: Optional[str] = None) -> int:
    """挖一个视频的真实评论，失败返回0；遇风控熔断异常向上抛出中止整批。"""
    from app.services import safety_guard
    max_c, reply_l2, dedup_c = _mine_opts(is_more=bool(mark_status))
    try:
        comments = await douyin_scraper.mine_comments(aweme_id, max_c, include_level2=reply_l2)
        if comments:
            n = _persist_comments(video_id, comments, dedup=dedup_c)
            if mark_status:
                _set_video_status(video_id, mark_status)
            return n
    except safety_guard.RiskControlTripped:
        raise
    except Exception as e:
        if safety_guard.is_circuit_breaker_enabled() and safety_guard.detect_risk_signal(str(e)):
            raise safety_guard.RiskControlTripped(str(e))
        log(f"【抓取】挖评论失败 {aweme_id}：{e}", "warn")
    if mark_status:
        _set_video_status(video_id, mark_status)
    return 0


async def mine_video(video_id: int) -> dict:
    """监控页：手动挖掘某视频的新评论并重新打分（受冷却保护期与风控熔断保护）。"""
    from app.services import safety_guard
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        msg = f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不挖掘"
        log(f"【监控·护栏】{msg}", "warn")
        return {"new_comments": 0, "new_leads": 0, "circuit_broken": True, "stop_reason": msg}
    in_hours, hours_msg = safety_guard.check_active_hours()
    if not in_hours:
        log(f"【监控·护栏】{hours_msg}", "warn")
        return {"new_comments": 0, "new_leads": 0, "circuit_broken": True,
                "outside_active_hours": True, "stop_reason": hours_msg}
    with Session(engine) as s:
        v = s.get(Video, video_id)
        if not v:
            return {"error": "视频不存在"}
        aweme_id = v.aweme_id
    try:
        n = await _mine_one(video_id, aweme_id, "监控中")
    except safety_guard.RiskControlTripped as e:
        msg = safety_guard.trip_circuit_breaker("监控挖掘", str(e))
        return {"new_comments": 0, "new_leads": 0, "circuit_broken": True, "stop_reason": msg}
    score = await asyncio.to_thread(intent_ai.score_pending)
    return {"new_comments": n, "circuit_broken": False, **score}
