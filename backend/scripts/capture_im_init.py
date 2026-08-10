# -*- coding: utf-8 -*-
"""广角捕获：抓所有 *.douyin.com 的 API 请求+响应(含body)，定位 IM SDK token/ts_sign 的下发接口。
用户：打开聊天面板 + 发一条消息。完成后我读 data/im_init_capture.jsonl 分析。"""
import asyncio, base64, json
from datetime import datetime
from pathlib import Path
from app.services import douyin_client

OUT = Path(__file__).resolve().parents[1] / "data" / "im_init_capture.jsonl"
SKIP_EXT = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".woff", ".woff2", ".ico", ".svg", ".mp4", ".m3u8")


def _t():
    return datetime.now().strftime("%H:%M:%S")


def write(e):
    e["t"] = _t()
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")


def on_request(req):
    url = req.url
    if "douyin.com" not in url or url.endswith(SKIP_EXT):
        return
    if not any(x in url for x in ("/api/", "/aweme/", "imapi", "/web/im", "/passport", "/v1/", "/v2/", "/v3/", "im/", "mcs", "secsdk")):
        return
    post = req.post_data_buffer
    e = {"dir": "REQ", "method": req.method, "url": url, "headers": dict(req.headers),
         "post": (base64.b64encode(bytes(post)).decode() if post else "")}
    write(e)


def on_response(resp):
    url = resp.url
    if "douyin.com" not in url or url.endswith(SKIP_EXT):
        return
    async def grab():
        try:
            body = await resp.body()
            if not body:
                return
            raw = body.decode("utf-8", "replace")
            # 只记录可能含 token 的响应：含 hash. 或 ts.2. 或 token 字样
            if "hash." in raw or "ts.2." in raw or '"token"' in raw or "access_token" in raw or "im_token" in raw:
                write({"dir": "RES_TOKEN", "status": resp.status, "url": url,
                       "body": raw[:2000]})
        except Exception:
            pass
    asyncio.create_task(grab())


async def main():
    if OUT.exists():
        OUT.unlink()
    print(f"[init-capture] 启动(已登录态) → {OUT}", flush=True)
    pw, browser, ctx = await douyin_client.get_context(headless=False)
    ctx.on("request", on_request)
    ctx.on("response", on_response)
    page = await ctx.new_page()
    await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
    print("[init-capture] 浏览器已开。请：打开私信面板 → 发一条消息。完成后告诉我。", flush=True)
    try:
        while True:
            await asyncio.sleep(1)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        try:
            await ctx.close(); await browser.close(); await pw.stop()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())
