# -*- coding: utf-8 -*-
"""验证「搜索只需一次性人机验证，之后可纯 HTTP 后台」假设。
流程：①纯HTTP基线(预期2483) → ②可见浏览器搜指定词(出验证码则人工过)→刷新cookie → ③再用刷新后cookie纯HTTP搜索。
用法：.venv/bin/python scripts/test_search_verify.py
"""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/ 可导入
from app.services import dm_api
from app.services.douyin_client import get_context
from app.config import settings
from app.dysp.dy_apis.douyin_api import DouyinAPI

QUERY = "<你的行业关键词>"   # TODO: 替换为你要测试的搜索词
SEARCH_URL = f"https://www.douyin.com/search/{QUERY}?type=video"


def pure_http_search(tag):
    auth = dm_api.load_auth(force=True)
    r = DouyinAPI.search_general_work(auth, QUERY, sort_type="0", publish_time="0", offset="0")
    data = r.get("data") or []
    vids = [d for d in data if isinstance(d, dict) and d.get("aweme_info")]
    print(f"[{tag}] status_code={r.get('status_code')} msg={r.get('status_msg')!r} data={len(data)} 视频={len(vids)}")
    return r, vids


async def main():
    print("== ① 纯HTTP 基线 ==")
    pure_http_search("基线")

    print("\n== ② 可见浏览器搜索（出验证码请在窗口中完成，最多等 100s）==")
    pw, browser, ctx = await get_context(headless=False)
    page = await ctx.new_page()
    got = {"ok": False, "last_status": None}

    async def on_resp(resp):
        if "/aweme/v1/web/general/search/single/" in resp.url:
            try:
                d = await resp.json()
                got["last_status"] = d.get("status_code")
                if d.get("data"):
                    got["ok"] = True
            except Exception:
                pass
    page.on("response", lambda r: asyncio.ensure_future(on_resp(r)))
    try:
        await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=30000)
    except Exception:
        pass
    for _ in range(100):
        await asyncio.sleep(1)
        if got["ok"]:
            break
    await ctx.storage_state(path=str(settings.storage_state_path))
    await page.close(); await ctx.close(); await browser.close(); await pw.stop()
    print(f"  浏览器搜索拿到数据: {got['ok']} | 末次 status_code={got['last_status']} | 已刷新 storage_state")

    print("\n== ③ 刷新cookie后 纯HTTP 搜索 ==")
    _, vids = pure_http_search("刷新后")
    for d in vids[:3]:
        a = d.get("aweme_info") or {}
        print(f"    - {a.get('aweme_id')} | {(a.get('desc') or '')[:36]}")
    print("\n结论:", "✅ 假设成立——一次性验证后纯HTTP可后台搜索" if vids else "❌ 仍不行——可能是签名/msToken问题，非验证")


asyncio.run(main())
