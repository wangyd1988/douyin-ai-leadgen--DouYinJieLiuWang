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
        r = requests.get(url, allow_redirects=True, timeout=10, verify=False,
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
    await page.close(); await ctx.close(); await browser.close(); await pw.stop()


# ---------------- 采集（纯 HTTP）----------------
async def search_videos(keyword: str, per_count: int = 20) -> list[dict]:
    """关键词搜索抖音视频（纯 HTTP；首次 2483 自动 warm-up）。"""
    log(f"【抓取】搜索关键词：{keyword}（目标 {per_count} 条）", "info")
    auth = _auth()
    videos: list[dict] = []
    offset = "0"
    warmed = False
    while len(videos) < per_count:
        res = await asyncio.to_thread(DouyinAPI.search_general_work, auth, keyword, "0", "0", offset)
        if res.get("status_code") == 2483:  # 需一次性 warm-up
            if warmed:
                log(f"【抓取】关键词「{keyword}」warm-up 后仍被拦(status=2483)", "warn")
                break
            await _search_warmup(keyword)
            auth = dm_api.load_auth(force=True)
            warmed = True
            continue
        data = res.get("data") or []
        if not data:
            break
        for d in data:
            a = (d.get("aweme_info") or {}) if isinstance(d, dict) else {}
            if a.get("aweme_id"):
                videos.append(_video_from_aweme(a, keyword))
        if res.get("has_more") != 1:
            break
        offset = str(int(offset) + len(data))
    # 去重 + 截断
    seen, out = set(), []
    for v in videos:
        if v["aweme_id"] and v["aweme_id"] not in seen:
            seen.add(v["aweme_id"]); out.append(v)
    out = out[:per_count]
    log(f"【抓取】关键词「{keyword}」获取 {len(out)} 个视频", "info")
    return out


async def get_author_videos(author_url: str, per_count: int = 20) -> list[dict]:
    """作者主页作品（纯 HTTP）。"""
    log(f"【抓取】作者主页：{author_url}", "info")
    auth = _auth()
    sec_uid = _extract_sec_uid(author_url)
    target = f"https://www.douyin.com/user/{sec_uid}" if sec_uid else author_url
    videos: list[dict] = []
    cursor = "0"
    while len(videos) < per_count:
        res = await asyncio.to_thread(DouyinAPI.get_user_work_info, auth, target, cursor)
        items = res.get("aweme_list") or []
        if not items:
            break
        for a in items:
            if a.get("aweme_id"):
                videos.append(_video_from_aweme(a, author_url))
        if res.get("has_more") != 1:
            break
        cursor = str(res.get("max_cursor") or "0")
    seen, out = set(), []
    for v in videos:
        if v["aweme_id"] not in seen:
            seen.add(v["aweme_id"]); out.append(v)
    out = out[:per_count]
    log(f"【抓取】作者「{author_url}」获取 {len(out)} 个作品", "info")
    return out


async def mine_comments(aweme_id: str, max_count: int = 50) -> list[dict]:
    """抓取某视频的一级评论（纯 HTTP，分页至 max_count）。"""
    log(f"【抓取】挖掘评论：视频 {aweme_id}", "info")
    auth = _auth()
    url = f"https://www.douyin.com/video/{aweme_id}"
    comments: list[dict] = []
    cursor = "0"
    while len(comments) < max_count:
        res = await asyncio.to_thread(DouyinAPI.get_work_out_comment, auth, url, cursor)
        items = res.get("comments") or []
        if not items:
            break
        for c in items:
            comments.append(_comment_from_raw(c))
        if res.get("has_more") != 1:
            break
        cursor = str(res.get("cursor") or "0")
    seen, out = set(), []
    for c in comments:
        if c["cid"] and c["cid"] not in seen:
            seen.add(c["cid"]); out.append(c)
    out = out[:max_count]
    log(f"【抓取】视频 {aweme_id} 获取 {len(out)} 条评论", "info")
    return out


async def scrape_video_page(url: str, max_comments: int = 60) -> dict:
    """链接采集：headless 浏览器（无窗口）拿视频标题/详情 + 拦截评论。

    抖音对 /aweme/detail/ 接口与视频页 HTML 均做非浏览器静默拦截（纯 HTTP 返回空），
    故视频元数据由 headless 浏览器渲染取得；评论一并在此拦截。全程不弹窗。
    """
    log(f"【抓取】视频页：{url}", "info")
    if not douyin_client.storage_exists():
        raise RuntimeError("未登录抖音：请先在前端扫码登录")
    url = await asyncio.to_thread(_resolve_url, url)
    aweme_id = _extract_aweme_id(url)
    pw, browser, ctx = await douyin_client.get_context(headless=True)
    page = await ctx.new_page()
    comments_raw: list = []
    detail_raw: list = []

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
    title = ""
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
    await page.close(); await ctx.close(); await browser.close(); await pw.stop()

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
