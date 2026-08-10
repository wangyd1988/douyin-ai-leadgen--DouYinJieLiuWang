# -*- coding: utf-8 -*-
"""捕获+回放三连测(2026-08-09)：抓真人 /send → 用纯 requests 发三种 body,定路线：
  ① 原样重发   ② 重序列化(语义不变,字节会变)   ③ 改内容+新 client_message_id/stime 再重序列化
判定 bd-ticket 头是否与 body 字节绑定 → 决定能否纯 API 改内容/换目标。
已确认：真人请求原样回放=message OK；本脚本进一步测改写边界。持久化 profile 免登录。"""
import asyncio, json, os, sys, time, uuid, requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 让 app 包可导入
from playwright.async_api import async_playwright
from app.dysp.static import Request_pb2 as ReqProto, Response_pb2 as RespProto
from app.dysp.dy_apis.douyin_api import protobuf_to_dict

requests.packages.urllib3.disable_warnings()
PROFILE = os.path.abspath("data/browser_profile")  # 持久化配置：登录一次,之后免登录
cap = {}   # url / headers / body


async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE, headless=False,
            args=['--disable-blink-features=AutomationControlled'])
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        def on_req(req):
            if "imapi.douyin.com" in req.url:
                print(f"[imapi] {req.method} /{req.url.split('?')[0].rsplit('/', 1)[-1]}", flush=True)
            if cap:
                return
            if (req.method == "POST" and req.post_data_buffer
                    and req.url.split('?')[0].rsplit('/', 1)[-1] == "send"):
                cap["url"] = req.url
                cap["headers"] = dict(req.headers)
                cap["body"] = bytes(req.post_data_buffer)
                print(f"\n[捕获] /send len={len(cap['body'])}", flush=True)

        ctx.on("request", on_req)
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
        print("[等待] 请【手动发一条私信】(给任何人)。", flush=True)
        for _ in range(180):
            if cap:
                break
            await asyncio.sleep(1)
        if not cap:
            print("[超时] 没抓到 /send。"); await ctx.close(); return
        cookies = {c['name']: c['value'] for c in await ctx.cookies()}
        await ctx.close()

    hdrs = {k: v for k, v in cap["headers"].items()
            if k.lower() not in ("content-length", "cookie", "host", ":authority", ":method", ":path", ":scheme")}

    def post(body: bytes, label: str):
        try:
            r = requests.post(cap["url"], headers=hdrs, cookies=cookies, data=body, verify=False, timeout=20)
        except Exception as e:
            print(f"[{label}] 请求异常 {e}"); return
        try:
            pr = RespProto.Response(); pr.ParseFromString(r.content)
            msg = protobuf_to_dict(pr).get('message')
        except Exception:
            msg = f"<非protobuf {r.content[:40]!r}>"
        print(f"[{label}] HTTP {r.status_code} message={msg!r}", flush=True)

    # ① 原样重发(基线,应 OK)
    post(cap["body"], "①原样")
    # ② 重序列化(语义不变,但字节已变:1431->1425)
    m = ReqProto.Request(); m.ParseFromString(cap["body"])
    rs = m.SerializeToString()
    print(f"[②] 重序列化 {len(cap['body'])}->{len(rs)} 字节{'相同' if rs == cap['body'] else '不同'}", flush=True)
    post(rs, "②重序列化")
    # ③ 改内容 + 新 client_message_id/stime(identity_security_token 等全保留)
    cmid = str(uuid.uuid4())
    content = json.dumps({"aweType": 700, "type": 0, "richTextInfos": [], "text": "API改写测试，请忽略～"},
                         ensure_ascii=False, separators=(',', ':'))
    m.body.send_message_body.content = content
    m.body.send_message_body.client_message_id = cmid
    for ev in m.body.send_message_body.ext:
        if ev.key == "s:client_message_id":
            ev.value = cmid
        if ev.key == "s:stime":
            ev.value = str(int(time.time() * 1000))
    post(m.SerializeToString(), "③改内容")

    print("\n[判定]")
    print("  ①②③ 都 OK    → bd-ticket 与 body 字节无关,可自由改内容/换目标 → 纯 API 批量可行 ✅")
    print("  ①OK ②③失败  → bd-ticket 绑定 body 字节 → 每请求须用 bd_ticket.py+web_protect 重签头")
    print("  仅 ①OK,②即败 → bd-ticket 强字节绑定(连重序列化都过不了),改写更不行")


asyncio.run(main())
