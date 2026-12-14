"""抖音采集：作者/搜索/评论走纯 HTTP（DouyinAPI + a_bogus 签名）；链接采集走 headless 浏览器。

- 作者作品 / 关键词搜索 / 作品评论：纯后台 requests，不弹窗。搜索首次 2483 自动一次性 warm-up。
- 链接采集（scrape_video_page）：headless 浏览器（无窗口）拿标题+评论。
  原因：抖音对 /aweme/detail/ 接口与视频页 HTML 均做「非浏览器」静默拦截（纯 HTTP 返回空），
  视频标题/作者只能由 headless 浏览器渲染取得；该路径原本就无窗口。
- 浏览器仅用于：① 扫码登录 ② 搜索一次性 warm-up ③ 链接采集（headless 无窗）。

返回结构与旧版本一致（_video_from_aweme / _comment_from_raw 复用），pipeline.py 无需改动。
"""
import asyncio
import re

import requests
requests.packages.urllib3.disable_warnings()

from app.config import settings
from app.schemas import log
from app.services import dm_api, douyin_client
from app.dysp.dy_apis.douyin_api import DouyinAPI


# ---------------- 解析工具（与抖音原始 aweme/comment 结构对齐）----------------
def _video_from_aweme(a: dict, keyword: str = "") -> dict:
    author = a.get("author") or a.get("author_info") or {}
    stats = a.get("statistics") or a.get("stats") or {}
    aweme_id = str(a.get("aweme_id") or a.get("item_id") or "")
    return {
        "aweme_id": aweme_id,
        "title": (a.get("desc") or "")[:120],
        "cover": (a.get("video") or {}).get("cover", {}).get("url_list", [""])[0] if a.get("video") else "",
        "author_nickname": author.get("nickname", ""),
        "author_sec_uid": author.get("sec_uid", ""),
        "digg_count": int(stats.get("digg_count") or 0),
        "comment_count": int(stats.get("comment_count") or 0),
        "create_time": int(a.get("create_time") or 0),
        "video_url": f"https://www.douyin.com/video/{aweme_id}" if aweme_id else "",
        "collect_keyword": keyword,
    }


def _comment_from_raw(c: dict) -> dict:
    user = c.get("user") or {}
    return {
        "cid": str(c.get("cid") or ""),
        "text": c.get("text", ""),
        "nickname": user.get("nickname", ""),
        "sec_uid": user.get("sec_uid", ""),
        "uid": str(user.get("uid") or user.get("id") or ""),
        "douyin_id": str(user.get("short_id") or user.get("unique_id") or ""),
        "digg_count": int(c.get("digg_count") or 0),
        "ip_region": c.get("ip_label", "") or c.get("region", ""),
        "create_time": int(c.get("create_time") or 0),
        "reply_to": str(c.get("reply_id") or ""),
    }


def _extract_aweme_id(url: str) -> str:
    m = re.search(r"/(\d{15,})(?:\?|$|/)", url)
    if m:
        return m.group(1)
    m = re.search(r"modal_id=(\d+)", url)
    return m.group(1) if m else ""


def _extract_sec_uid(url: str) -> str:
    m = re.search(r"/user/(MS4wLjAB[\w\-]+)", url)
    return m.group(1) if m else ""


def _resolve_url(url: str) -> str:
    """短链(v.douyin.com/xxx)跟随重定向，拿到真实作品 URL。"""
    if "douyin.com/video/" in url or "modal_id=" in url:
        return url
    try:
        from app.services import proxy_pool
        r = requests.get(url, allow_redirects=True, timeout=10, verify=False,
                         proxies=proxy_pool.get_requests_proxies(),
                         headers={"User-Agent": "Mozilla/5.0"})
        return r.url or url
    except Exception:
        return url


def _auth():
    """加载登录态（纯 cookie，不开浏览器）。未登录抛清晰错误。"""
    if not douyin_client.storage_exists():
        raise RuntimeError("未登录抖音：请先在前端扫码登录")
    return dm_api.load_auth()


# ---------------- 搜索一次性 warm-up（唯一会弹可见窗口的采集步骤）----------------
async def _search_warmup(query: str) -> None:
    """搜索返回 2483「请先登录」时，弹可见窗口访问一次搜索页，刷新 cookie。
    经实测：即便窗口看似未登录、未出现结果，访问一次即会下发解锁 cookie，此后纯 HTTP 搜索即可后台进行。
    """
    log("【抓取】⚠️ 搜索首次需要人机验证，已弹出浏览器窗口（请在窗口中完成验证或稍候）…", "warn")
    url = f"https://www.douyin.com/search/{query}?type=video"
    pw, browser, ctx = await douyin_client.get_context(headless=False)
    page = None
    try:
        page = await ctx.new_page()
        ok = {"v": False}

        async def on_resp(resp):
            if "/aweme/v1/web/general/search/single/" in resp.url:
                try:
                    d = await resp.json()
                    if d.get("data"):
                        ok["v"] = True
                except Exception:
                    pass
        page.on("response", lambda r: asyncio.ensure_future(on_resp(r)))
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception:
            pass
        for _ in range(25):  # 最多等 25s：页面加载 / 人机验证 / cookie 下发
            await asyncio.sleep(1)
            if ok["v"]:
                break
        try:
            await ctx.storage_state(path=str(settings.storage_state_path))
            log("【抓取】搜索 warm-up 完成，cookie 已刷新", "info")
        except Exception:
            pass
    finally:
        for obj, meth in ((page, "close"), (ctx, "close"), (browser, "close"), (pw, "stop")):
            if obj:
                try:
                    await getattr(obj, meth)()
                except Exception:
                    pass


_SORT_MAP = {"综合排序": "0", "最多点赞": "1", "最新发布": "2"}
_TIME_MAP = {"不限": "0", "一天内": "1", "七天内": "7", "一周内": "7", "半年内": "180"}
_DUR_MAP = {"不限": "", "1分钟以内": "0-1", "1-5分钟": "1-5", "5分钟以上": "5-10000"}

_MAX_SEARCH_PAGES = 5
_MAX_AUTHOR_PAGES = 5
_MAX_COMMENT_PAGES = 10


async def _page_pause() -> None:
    """分页间的礼貌停顿（复用护栏配置，若 scrape_delay_max==0 则不等待）。"""
    from app.services import safety_guard
    d = safety_guard.random_scrape_delay()
    if d > 0:
        await asyncio.sleep(min(d, 2.5))


# ---------------- 采集（纯 HTTP）----------------
async def search_videos(keyword: str, per_count: int = 20,
                        time_range: str = "不限", duration: str = "不限",
                        sort: str = "综合排序") -> list[dict]:
    """关键词搜索抖音视频（纯 HTTP；首次 2483 自动 warm-up；含分页硬封顶与游标停滞防死循环）。"""
    log(f"【抓取】搜索关键词：{keyword}（目标 {per_count} 条，{sort}/{time_range}/{duration}）", "info")
    auth = _auth()
    sort_type = _SORT_MAP.get(sort, "0")
    publish_time = _TIME_MAP.get(time_range, "0")
    filter_duration = _DUR_MAP.get(duration, "")
    videos: list[dict] = []
    seen_ids: set[str] = set()
    offset = "0"
    warmed = False
    pages = 0
    from app.services import proxy_pool, safety_guard
    while len(videos) < per_count and pages < _MAX_SEARCH_PAGES:
        if safety_guard.get_cooldown_status()["active"]:
            break
        res = await asyncio.to_thread(
            DouyinAPI.search_general_work, auth, keyword,
            sort_type, publish_time, offset, filter_duration,
            proxies=proxy_pool.get_requests_proxies(),
        ) or {}
        if res.get("status_code") == 2483:  # 需一次性 warm-up
            if warmed:
                log(f"【抓取】关键词「{keyword}」warm-up 后仍被拦(status=2483)", "warn")
                if safety_guard.is_circuit_breaker_enabled():
                    raise safety_guard.RiskControlTripped("搜索接口 warm-up 后仍返回 2483")
                break
            await _search_warmup(keyword)
            auth = dm_api.load_auth(force=True)
            warmed = True
            continue
        pages += 1
        status_msg = str((res or {}).get("status_msg") or "")
        if status_msg and safety_guard.detect_risk_signal(status_msg) and safety_guard.is_circuit_breaker_enabled():
            raise safety_guard.RiskControlTripped(f"搜索返回风控信号: {status_msg}")
        data = (res or {}).get("data") or []
        if not data:
            break
        added = 0
        for d in data:
            a = (d.get("aweme_info") or {}) if isinstance(d, dict) else {}
            aid = str(a.get("aweme_id") or "")
            if aid and aid not in seen_ids:
                seen_ids.add(aid)
                videos.append(_video_from_aweme(a, keyword))
                added += 1
        if res.get("has_more") != 1 or added == 0:
            break
        next_offset = str(int(offset) + len(data))
        if next_offset == offset:
            break
        offset = next_offset
        if len(videos) < per_count and pages < _MAX_SEARCH_PAGES:
            await _page_pause()
    out = videos[:per_count]
    log(f"【抓取】关键词「{keyword}」获取 {len(out)} 个视频", "info")
    return out


async def get_author_videos(author_url: str, per_count: int = 20) -> list[dict]:
    """作者主页作品（纯 HTTP；含分页硬封顶与 max_cursor 停滞保护）。"""
    log(f"【抓取】作者主页：{author_url}", "info")
    auth = _auth()
    sec_uid = _extract_sec_uid(author_url)
    target = f"https://www.douyin.com/user/{sec_uid}" if sec_uid else author_url
    videos: list[dict] = []
    seen_ids: set[str] = set()
    cursor = "0"
    pages = 0
    from app.services import proxy_pool, safety_guard
    while len(videos) < per_count and pages < _MAX_AUTHOR_PAGES:
        if safety_guard.get_cooldown_status()["active"]:
            break
        res = await asyncio.to_thread(
            DouyinAPI.get_user_work_info, auth, target, cursor,
            proxies=proxy_pool.get_requests_proxies(),
        ) or {}
        pages += 1
        status_msg = str((res or {}).get("status_msg") or "")
        if status_msg and safety_guard.detect_risk_signal(status_msg) and safety_guard.is_circuit_breaker_enabled():
            raise safety_guard.RiskControlTripped(f"作者作品接口风控: {status_msg}")
        items = (res or {}).get("aweme_list") or []
        if not items:
            break
        added = 0
        for a in items:
            aid = str(a.get("aweme_id") or "")
            if aid and aid not in seen_ids:
                seen_ids.add(aid)
                videos.append(_video_from_aweme(a, author_url))
                added += 1
        if res.get("has_more") != 1 or added == 0:
            break
        next_cursor = str(res.get("max_cursor") or "")
        if not next_cursor or next_cursor == cursor or next_cursor == "0":
            break
        cursor = next_cursor
        if len(videos) < per_count and pages < _MAX_AUTHOR_PAGES:
            await _page_pause()
    out = videos[:per_count]
    log(f"【抓取】作者「{author_url}」获取 {len(out)} 个作品", "info")
    return out


async def mine_comments(aweme_id: str, max_count: int = 50,
                        include_level2: bool = False) -> list[dict]:
    """抓取某视频的评论（纯 HTTP，分页硬封顶 + 游标停滞防死循环；可选抓二级回复）。"""
    log(f"【抓取】挖掘评论：视频 {aweme_id}", "info")
    auth = _auth()
    url = f"https://www.douyin.com/video/{aweme_id}"
    comments: list[dict] = []
    seen_cids: set[str] = set()
    raw_parents: list[dict] = []
    cursor = "0"
    pages = 0
    from app.services import proxy_pool, safety_guard
    while len(comments) < max_count and pages < _MAX_COMMENT_PAGES:
        if safety_guard.get_cooldown_status()["active"]:
            break
        res = await asyncio.to_thread(
            DouyinAPI.get_work_out_comment, auth, url, cursor,
            proxies=proxy_pool.get_requests_proxies(),
        ) or {}
        pages += 1
        status_msg = str((res or {}).get("status_msg") or "")
        if status_msg and safety_guard.detect_risk_signal(status_msg) and safety_guard.is_circuit_breaker_enabled():
            raise safety_guard.RiskControlTripped(f"评论接口风控: {status_msg}")
        items = (res or {}).get("comments") or []
        if not items:
            break
        added = 0
        for c in items:
            parsed = _comment_from_raw(c)
            if parsed["cid"] and parsed["cid"] not in seen_cids:
                seen_cids.add(parsed["cid"])
                comments.append(parsed)
                added += 1
            if include_level2 and int(c.get("reply_comment_total") or 0) > 0:
                raw_parents.append(c)
        if res.get("has_more") != 1 or added == 0:
            break
        next_cursor = str(res.get("cursor") or "")
        if not next_cursor or next_cursor == cursor or next_cursor == "0":
            break
        cursor = next_cursor
        if len(comments) < max_count and pages < _MAX_COMMENT_PAGES:
            await _page_pause()

    # 按需抓二级评论（上限缩窄至 5 条主评论 + 礼貌停顿 + 风控检测）
    if include_level2 and raw_parents and len(comments) < max_count:
        for pc in raw_parents[:5]:
            if len(comments) >= max_count or safety_guard.get_cooldown_status()["active"]:
                break
            try:
                sub = await asyncio.to_thread(
                    DouyinAPI.get_work_inner_comment,
                    auth, {"aweme_id": aweme_id, "cid": str(pc.get("cid") or "")}, "0", "5",
                    proxies=proxy_pool.get_requests_proxies(),
                )
                sub_msg = str((sub or {}).get("status_msg") or "")
                if sub_msg and safety_guard.detect_risk_signal(sub_msg) and safety_guard.is_circuit_breaker_enabled():
                    raise safety_guard.RiskControlTripped(f"二级评论接口风控: {sub_msg}")
                for sc in (sub or {}).get("comments") or []:
                    parsed = _comment_from_raw(sc)
                    if parsed["cid"] and parsed["cid"] not in seen_cids:
                        seen_cids.add(parsed["cid"])
                        comments.append(parsed)
            except safety_guard.RiskControlTripped:
                raise
            except Exception:
                pass
            await _page_pause()

    out = comments[:max_count]
    log(f"【抓取】视频 {aweme_id} 获取 {len(out)} 条评论", "info")
    return out


async def scrape_video_page(url: str, max_comments: int = 60) -> dict:
    """链接采集：headless 浏览器（无窗口）拿视频标题/详情 + 拦截评论。

    抖音对 /aweme/detail/ 接口与视频页 HTML 均做非浏览器静默拦截（纯 HTTP 返回空），
    故视频元数据由 headless 浏览器渲染取得；评论一并在此拦截。全程不弹窗。
    """
    log(f"【抓取】视频页：{url}", "info")
    from app.services import safety_guard
    if safety_guard.get_cooldown_status()["active"]:
        raise safety_guard.RiskControlTripped("当前处于熔断冷却保护期，已拒绝打开视频页")
    if not douyin_client.storage_exists():
        raise RuntimeError("未登录抖音：请先在前端扫码登录")
    url = await asyncio.to_thread(_resolve_url, url)
    aweme_id = _extract_aweme_id(url)
    pw, browser, ctx = await douyin_client.get_context(headless=True)
    page = None
    comments_raw: list = []
    detail_raw: list = []
    title = ""
    try:
        page = await ctx.new_page()

        async def on_resp(resp):
            if "aweme/v1/web/comment/list" in resp.url:
                try:
                    comments_raw.append(await resp.json())
                except Exception:
                    pass
            elif "aweme/v1/web/aweme/detail" in resp.url:
                try:
                    detail_raw.append(await resp.json())
                except Exception:
                    pass
        page.on("response", lambda r: asyncio.ensure_future(on_resp(r)))
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=25000)
        except Exception:
            pass
        await asyncio.sleep(3)
        try:
            title = (await page.title()).replace(" - 抖音", "").strip()
        except Exception:
            pass
        for _ in range(6):  # 滚动加载评论
            try:
                await page.mouse.wheel(0, 1200)
            except Exception:
                pass
            await asyncio.sleep(1.2)
    finally:
        for obj, meth in ((page, "close"), (ctx, "close"), (browser, "close"), (pw, "stop")):
            if obj:
                try:
                    await getattr(obj, meth)()
                except Exception:
                    pass

    # 风控信号检测（链接采集同样遵循遇风控即熔断）
    from app.services import safety_guard
    if safety_guard.is_circuit_breaker_enabled():
        for d in (*detail_raw, *comments_raw):
            if not isinstance(d, dict):
                continue
            sc = d.get("status_code")
            smsg = str(d.get("status_msg") or "")
            if sc == 2483 or (smsg and safety_guard.detect_risk_signal(smsg)):
                raise safety_guard.RiskControlTripped(f"视频页返回风控信号: status_code={sc} {smsg}".strip())

    # 视频详情（若 detail 接口被拦截则用标题兜底）
    video = {"aweme_id": aweme_id, "title": title or "(视频)", "video_url": url,
             "author_nickname": "", "author_sec_uid": "", "digg_count": 0,
             "comment_count": 0, "create_time": 0, "collect_keyword": url}
    for d in detail_raw:
        a = d.get("aweme_detail") or {}
        if a.get("aweme_id"):
            video = _video_from_aweme(a, url); break
    # 评论
    seen, comments = set(), []
    for d in comments_raw:
        for c in (d.get("comments") or []):
            cid = str(c.get("cid") or "")
            if cid and cid not in seen:
                seen.add(cid); comments.append(_comment_from_raw(c))
    log(f"【抓取】视频页 {url} → aweme={aweme_id} | {video.get('title','')[:24]} | 评论 {len(comments)} 条", "info")
    return {"video": video, "comments": comments[:max_comments]}
