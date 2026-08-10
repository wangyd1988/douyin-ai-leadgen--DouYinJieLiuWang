# -*- coding: utf-8 -*-
"""测:Playwright 自动点「私信」能否抓到 create 模板 —— 去掉最后一步人手(2026-08-09)。
假设:rmc-nocaptcha 只阻断【面板渲染】,不阻断 create 请求发出 → 自动点击能抓到模板。
用法:
  python auto_capture.py "<目标主页URL>"
  或把 URL 写进 data/target_profile.txt 再跑(不带参数)
目标须是【从没私信过的人】,否则点私信走 get_message_by_init 而非 create。
"""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from playwright.async_api import async_playwright

PROFILE = os.path.abspath("data/browser_profile")
cre = {}            # create 捕获
imapi_log = []      # 所有触发的 imapi 端点


def get_target_url():
    if len(sys.argv) > 1:
        return sys.argv[1].strip()
    f = "data/target_profile.txt"
    if os.path.exists(f):
        return open(f).read().strip()
    return None


async def main():
    url = get_target_url()
    if not url:
        print("[需输入] 把一个【从没私信过的人】的主页 URL 作为参数传,")
        print("         或写入 data/target_profile.txt。例: https://www.douyin.com/user/MS4wLjAB...")
        return
    print(f"[目标主页] {url}", flush=True)

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE, headless=False,
            args=['--disable-blink-features=AutomationControlled'])
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        def on_req(req):
            if "imapi.douyin.com" in req.url:
                ep = req.url.split('?')[0].rsplit('/', 1)[-1]
                if ep not in imapi_log:
                    imapi_log.append(ep)
                    print(f"[imapi 触发] /{ep}", flush=True)
                if (ep == "create" and req.method == "POST"
                        and req.post_data_buffer and not cre):
                    cre["url"] = req.url
                    cre["headers"] = dict(req.headers)
                    cre["body"] = bytes(req.post_data_buffer)
                    print(f"[抓到 create ✅] body len={len(cre['body'])}", flush=True)

        ctx.on("request", on_req)
        await page.goto(url, wait_until="domcontentloaded")
        await asyncio.sleep(3)

        # 多 selector 兜底点「私信」
        candidates = [
            '[data-e2e="user-detail-message-button"]',
            '[data-e2e*="message"]',
            'button:has-text("私信")',
        ]
        clicked, used = False, None
        # 优先用文本定位(最稳)
        for sel in candidates:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=5000)
                    clicked, used = True, sel
                    break
            except Exception:
                continue
        if not clicked:
            try:
                loc = page.get_by_text("私信", exact=True).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=5000)
                    clicked, used = True, 'get_by_text("私信")'
            except Exception:
                pass
        print(f"[点击] {'点到「私信」: ' + used if clicked else '没找到可见的「私信」按钮'}", flush=True)

        for _ in range(30):              # 等 create 触发
            if cre:
                break
            await asyncio.sleep(1)

        nocap = await page.locator('iframe[src*="rmc-nocaptcha"], .IwtRYQen').count()
        cookies = {c['name']: c['value'] for c in await ctx.cookies()}
        await ctx.close()

    print("\n=== 汇总 ===")
    print(f"imapi 触发端点: {imapi_log}")
    print(f"rmc-nocaptcha/遮罩元素数: {nocap}")
    if cre:
        with open("data/_create_template.json", "w") as f:
            json.dump({"url": cre["url"], "headers": cre["headers"],
                       "body_b64": cre["body"].hex(), "cookies": cookies}, f)
        print("[落盘] data/_create_template.json")
        print("[结论] 自动点击【能】抓到 create 模板 ✅ → 全自动化可行,人手可去")
    elif imapi_log:
        print("[结论] 触发了 imapi 但没 create。可能:目标已有会话→走了 init。")
        print("       init 请求也带同一套鉴权头,可作 send 模板;create 模板换个从没私信过的人再试。")
    else:
        print("[结论] 自动点击【没】触发任何 imapi → rmc-nocaptcha 连请求都拦了 ❌")
        print("       → 自动抓取此路不通,退回半自动(人点一次)。")


asyncio.run(main())
