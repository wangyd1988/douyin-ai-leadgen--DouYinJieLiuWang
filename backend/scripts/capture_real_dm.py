# -*- coding: utf-8 -*-
"""启动可见浏览器（已登录态），监听捕获抖音 IM 相关请求/响应（完整 headers + protobuf body 解析），
落地 data/im_capture.jsonl。用户在该浏览器里发送一条私信即可。Ctrl+C 退出。

目的：拿到真人真实发送的 message/send 请求，与本项目代码生成的请求逐字段对比，定位缺失字段。"""
import asyncio
import base64
import json
from datetime import datetime
from pathlib import Path

from app.services import douyin_client

OUT = Path(__file__).resolve().parents[1] / "data" / "im_capture.jsonl"
KEYWORDS = ("imapi.douyin.com", "/message/send", "/conversation/", "/im/spa/",
            "message/send", "check_conversation", "stranger/get_conversation")


def _now():
    return datetime.now().strftime("%H:%M:%S")


def _parse(b: bytes, which: str):
    try:
        if which == "req":
            from app.dysp.static import Request_pb2 as M
        else:
            from app.dysp.static import Response_pb2 as M
        from google.protobuf.json_format import MessageToDict
        m = M.Request() if which == "req" else M.Response()
        m.ParseFromString(b)
        return MessageToDict(m, preserving_proto_field_name=True)
    except Exception as e:
        return {"_parse_error": f"{type(e).__name__}: {e}", "_len": len(b)}


def write(entry: dict):
    entry["t"] = _now()
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    short = f"[{entry.get('dir')}] {entry.get('method','')} {entry.get('status','')} {entry.get('url','')[:85]}"
    print(short, flush=True)


def on_request(req):
    url = req.url
    if not any(k in url for k in KEYWORDS):
        return
    post = req.post_data_buffer
    entry = {
        "dir": "REQ", "method": req.method, "url": url,
        "headers": dict(req.headers),
        "has_body": bool(post),
        "post_b64": base64.b64encode(post).decode() if post else "",
    }
    if post:
        entry["post_parsed"] = _parse(bytes(post), "req")
    write(entry)


def on_response(resp):
    url = resp.url
    if not any(k in url for k in KEYWORDS):
        return
    entry = {"dir": "RES", "status": resp.status, "url": url, "headers": dict(resp.headers)}
    write(entry)
    # body 异步读
    async def grab():
        try:
            body = await resp.body()
            if body:
                e = {"dir": "RES_BODY", "status": resp.status, "url": url,
                     "body_b64": base64.b64encode(body).decode(),
                     "body_parsed": _parse(bytes(body), "res")}
                write(e)
        except Exception as e:
            write({"dir": "RES_BODY_ERR", "url": url, "err": str(e)})
    asyncio.create_task(grab())


async def main():
    if OUT.exists():
        OUT.unlink()
    print(f"[capture] 启动可见浏览器（已登录态）… 捕获写入 {OUT}", flush=True)
    pw, browser, ctx = await douyin_client.get_context(headless=False)
    ctx.on("request", on_request)
    ctx.on("response", on_response)
    page = await ctx.new_page()
    await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
    print("[capture] 浏览器已打开。请在窗口里：进入某用户主页/私信 → 发送一条消息。", flush=True)
    print("[capture] 我会自动抓取 message/send 等请求。完成后告诉我，或 Ctrl+C 退出。", flush=True)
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
