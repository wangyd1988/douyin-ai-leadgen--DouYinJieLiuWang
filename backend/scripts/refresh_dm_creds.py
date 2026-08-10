# -*- coding: utf-8 -*-
"""从已登录的真人浏览器重新读取 web_protect/crypt_sdk 凭证，对比静态快照是否变化，
若变化则用新凭证重试 create_conversation，排除"凭证陈旧"假设。"""
import asyncio, json
from app.services import douyin_client

async def main():
    pw, browser, ctx = await douyin_client.get_context(headless=True)
    page = await ctx.new_page()
    try:
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(4)
        await page.mouse.wheel(0, 600)
        await asyncio.sleep(3)
        live_protect = await page.evaluate('localStorage["security-sdk/s_sdk_sign_data_key/web_protect"]')
        live_crypt = await page.evaluate('localStorage["security-sdk/s_sdk_crypt_sdk"]')
        print("[live] web_protect 前60字:", (live_protect or "")[:60])
        print("[live] crypt_sdk   前60字:", (live_crypt or "")[:60])
    finally:
        await page.close(); await ctx.close(); await browser.close(); await pw.stop()

    # 对比快照
    snap = json.load(open("data/storage_state.json", encoding="utf-8"))
    sp = sc = None
    for o in snap.get("origins", []):
        for it in o.get("localStorage", []):
            if it.get("name") == "security-sdk/s_sdk_sign_data_key/web_protect": sp = it.get("value")
            elif it.get("name") == "security-sdk/s_sdk_crypt_sdk": sc = it.get("value")
    print("\n[对比] web_protect 相同?", live_protect == sp, "| crypt_sdk 相同?", live_crypt == sc)

    # 用 live 凭证重试 create（全新 uid，安全不发消息）
    if live_protect and live_crypt:
        from app.dysp.builder.auth import DouyinAuth
        from app.dysp.dy_apis.douyin_api import DouyinAPI, protobuf_to_dict
        import requests; requests.packages.urllib3.disable_warnings()
        from app.dysp.builder.header import HeaderBuilder, HeaderType
        from app.dysp.builder.proto import ProtoBuilder
        from app.dysp.static import Response_pb2 as ResponseProto
        cookies = {c["name"]: c["value"] for c in snap.get("cookies", [])}
        auth = DouyinAuth(); auth.perepare_auth("", live_protect, live_crypt)
        auth.cookie = cookies; auth.cookie.pop("msToken", None)
        auth.cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        my = auth.get_uid()
        for to in [1000000000000000]:  # TODO: 替换为测试 uid
            rp = ProtoBuilder.build_create_conversation_request(auth, to, my)
            h = HeaderBuilder().build(HeaderType.PROTOBUF); h.set_header("referer", "https://www.douyin.com/")
            r = requests.post("https://imapi.douyin.com/v2/conversation/create", headers=h.get(),
                              cookies=auth.cookie, data=rp.SerializeToString(), verify=False)
            try:
                p = ResponseProto.Response(); p.ParseFromString(r.content); d = protobuf_to_dict(p)
                cib = d.get("body", {}).get("create_conversation_v2_body", {})
                info = cib.get("conversation_info_list", [{}])[0] if cib else {}
                print(f"[retry create {to}] msg={d.get('message')} cid={info.get('conversation_id')}")
            except Exception as e:
                print(f"[retry create {to}] 解析失败 len={len(r.content)}")

asyncio.run(main())
