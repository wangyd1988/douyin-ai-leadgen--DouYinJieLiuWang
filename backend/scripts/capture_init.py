# -*- coding: utf-8 -*-
"""抓 get_message_by_init,看它带不带 send 所需鉴权(identity_security_token + bd-ticket)。
init 在点「私信」打开会话面板时自动触发(无需打字=不被 nocaptcha 拦)。
若 init 带这两样 → 全自动抓取可行(自动点私信抓 init→复用其鉴权发 send)。
用法:python capture_init.py "<任意已私信过的人主页URL>"  (已私信→点私信走 init 不走 create)
"""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from playwright.async_api import async_playwright
from app.dysp.static import Request_pb2 as Req
from app.dysp.dy_apis.douyin_api import protobuf_to_dict

PROFILE = os.path.abspath("data/browser_profile")
cap = {}


def get_url():
    if len(sys.argv) > 1:
        return sys.argv[1].strip()
    f = "data/target_profile.txt"
    return open(f).read().strip() if os.path.exists(f) else None


async def main():
    url = get_url()
    if not url:
        print("[需输入] 主页URL作参数,或写 data/target_profile.txt"); return
    print(f"[目标] {url}", flush=True)
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE, headless=False,
            args=['--disable-blink-features=AutomationControlled'])
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        imapi_seen = []

        def on_req(req):
            if "imapi.douyin.com" in req.url:
                ep = req.url.split('?')[0].rsplit('/', 1)[-1]
                if ep not in imapi_seen:
                    imapi_seen.append(ep)
                    print(f"[imapi] /{ep}", flush=True)
                if ep == "get_message_by_init" and req.method == "POST" and req.post_data_buffer and not cap:
                    cap["url"] = req.url
                    cap["headers"] = dict(req.headers)
                    cap["body"] = bytes(req.post_data_buffer)
                    print(f"[抓到 init ✅] len={len(cap['body'])}", flush=True)
        ctx.on("request", on_req)
        await page.goto(url, wait_until="domcontentloaded")
        await asyncio.sleep(3)
        for sel in ['[data-e2e="user-detail-message-button"]', '[data-e2e*="message"]',
                    'button:has-text("私信")']:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=5000); print(f"[点击] {sel}", flush=True); break
            except Exception:
                continue
        else:
            try:
                loc = page.get_by_text("私信", exact=True).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=5000); print("[点击] get_by_text", flush=True)
            except Exception:
                print("[点击] 没找到可见「私信」按钮", flush=True)
        for _ in range(25):
            if "url" in cap:
                break
            await asyncio.sleep(1)
        cookies = {c['name']: c['value'] for c in await ctx.cookies()}
        cap["cookies"] = cookies
        await ctx.close()

    if "url" not in cap:
        print(f"[超时] 没抓到 init。imapi 见过: {imapi_seen}", flush=True); return
    with open("data/_init_template.json", "w") as f:
        json.dump({"url": cap["url"], "headers": cap["headers"],
                   "body_b64": cap["body"].hex(), "cookies": cookies}, f)
    print("[落盘] data/_init_template.json\n")

    # dump:body headers map 有没有 identity_security_*;HTTP 头有没有 bd-ticket
    m = Req.Request(); m.ParseFromString(cap["body"])
    hm = {k: v for k, v in m.headers.items()}
    print("init auth_type =", m.auth_type, "| 顶层 token?", bool(m.token), "| ts_sign?", bool(m.ts_sign))
    ident = [k for k in hm if "identity" in k or "security" in k]
    print("body headers map 里 identity_security_* :", ident or "【无】")
    for k in ident:
        print(f"   {k} = {hm[k][:70]}")
    bd = [k for k in cap["headers"] if "bd-ticket" in k.lower()]
    print("HTTP 头 bd-ticket-guard-* :", bd or "【无】")
    print("\n[判定]")
    if ident and bd:
        print("  init 带了 identity_security_token + bd-ticket ✅ → 可作 send 鉴权源,全自动有戏")
    elif ident:
        print("  init 只带 identity_security_token(无 bd-ticket)→ token 可复用,但 bd-ticket 仍需另法")
    elif bd:
        print("  init 只带 bd-ticket(无 identity token)→ bd-ticket 可复用看是否跨路径有效")
    else:
        print("  init 两者都无 → 与 create 同属轻端点。send 鉴权只能来自真实 send(需面板打字=被拦)→ 路线B半自动成立")


asyncio.run(main())
