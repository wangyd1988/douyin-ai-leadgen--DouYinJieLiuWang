# -*- coding: utf-8 -*-
"""决定性测试：开浏览器(已登录) → 读即时 localStorage 凭证 → 同进程内立刻 create+send。
验证"凭证轮换导致静态快照失效、需即时读取"假设。"""
import asyncio, json, requests
from playwright.async_api import async_playwright
from app.dysp.builder.auth import DouyinAuth
from app.dysp.dy_apis.douyin_api import DouyinAPI, protobuf_to_dict
from app.dysp.builder.header import HeaderBuilder, HeaderType
from app.dysp.builder.proto import ProtoBuilder
from app.dysp.static import Response_pb2 as ResponseProto

requests.packages.urllib3.disable_warnings()
STORAGE = "data/storage_state.json"
MY = 1000000000000000          # TODO: 替换为你的抖音 uid
TO = 2000000000000000          # TODO: 替换为测试目标 uid
# 快照里的旧 ticket，用于对比是否轮换
SNAP_TICKET = "hash.0ztwvnmuOVVGrZSaEOtzHJSwV1tO7mwq0K1LaY70o/Q="


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, args=['--disable-blink-features=AutomationControlled'])
        ctx = await browser.new_context(storage_state=STORAGE)
        page = await ctx.new_page()
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
        await asyncio.sleep(5); await page.mouse.wheel(0, 600); await asyncio.sleep(4)
        wp = await page.evaluate('localStorage["security-sdk/s_sdk_sign_data_key/web_protect"]')
        cr = await page.evaluate('localStorage["security-sdk/s_sdk_crypt_sdk"]')
        cookies = {c['name']: c['value'] for c in await ctx.cookies()}
        await browser.close()

    fresh_ticket = json.loads(json.loads(wp)['data'])['ticket']
    print(f"[creds] 快照ticket={SNAP_TICKET[:30]}")
    print(f"[creds] 即时ticket={fresh_ticket[:30]}  轮换={'是(不同)' if fresh_ticket!=SNAP_TICKET else '否(相同)'}")

    auth = DouyinAuth(); auth.perepare_auth("", wp, cr)
    auth.cookie = cookies; auth.cookie.pop("msToken", None)
    auth.cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())

    # create(全新目标, 不发消息)
    rp = ProtoBuilder.build_create_conversation_request(auth, TO, MY)
    h = HeaderBuilder().build(HeaderType.PROTOBUF); h.set_header('referer', 'https://www.douyin.com/')
    h.with_bd('/v2/conversation/create', auth)
    r = requests.post("https://imapi.douyin.com/v2/conversation/create", headers=h.get(),
                      cookies=auth.cookie, data=rp.SerializeToString(), verify=False)
    pr = ResponseProto.Response(); pr.ParseFromString(r.content); d = protobuf_to_dict(pr)
    print(f"[create] msg={d.get('message')}")
    cib = d.get('body', {}).get('create_conversation_v2_body', {})
    if not cib:
        print("[create] 失败，停止"); return
    info = cib.get('conversation_info_list', [{}])[0]
    cid, sid, tk = info['conversation_id'], int(info['conversation_short_id']), info['ticket']
    print(f"[create] OK cid={cid}")
    # send(真发!)
    ok = DouyinAPI.send_msg(auth, cid, sid, tk, "API直连测试，请忽略～")
    print(f"[send] 返回={ok}")


asyncio.run(main())
