# -*- coding: utf-8 -*-
"""WebSocket 帧捕获：定位 frontier IM 的 token 在哪个 WS 鉴权帧里。
用户：打开私信面板 + 发一条消息。完成后我读 data/ws_capture.jsonl 分析。"""
import asyncio, json
from datetime import datetime
from pathlib import Path
from app.services import douyin_client

OUT = Path(__file__).resolve().parents[1] / "data" / "ws_capture.jsonl"


def _t():
    return datetime.now().strftime("%H:%M:%S")


def write(e):
    e["t"] = _t()
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")
    s = str(e.get("payload", ""))[:90]
    print(f"[{e['dir']}] {e.get('url','')[:55]} {s}", flush=True)


async def main():
    if OUT.exists():
        OUT.unlink()
    print(f"[ws] 启动(已登录态) → {OUT}", flush=True)
    pw, browser, ctx = await douyin_client.get_context(headless=False)

    def on_ws(ws):
        write({"dir": "WS_OPEN", "url": ws.url})
        ws.on("framesent", lambda d: write({"dir": "SENT", "url": ws.url, "payload": d}))
        ws.on("framereceived", lambda d: write({"dir": "RECV", "url": ws.url, "payload": d}))
        ws.on("socketerror", lambda d: write({"dir": "ERR", "url": ws.url, "payload": str(d)}))

    ctx.on("websocket", on_ws)
    page = await ctx.new_page()
    await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
    print("[ws] 浏览器已开。请：打开私信面板 → 发一条消息。完成后告诉我。", flush=True)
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
