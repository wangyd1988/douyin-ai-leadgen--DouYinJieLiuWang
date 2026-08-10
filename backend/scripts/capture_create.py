# -*- coding: utf-8 -*-
"""抓真人 create_conversation 请求 + 其响应,确认结构 → 为纯 API 造新会话铺路(2026-08-09)。
已证 send 链路全通(改内容/换目标 OK,鉴权头跨目标恒定)。剩:create 一个【全新 lead】的会话。
本脚本:浏览器里给【从没私信过的人】开/发一条 → 抓 /v2/conversation/create 的 body+headers+响应,
dump 结构(participants/idempotent_id/conversation_type + 响应里 conv 三件套),并落盘 _create_body.bin。
顺手做一次纯 API 幂等回放(原样+新 idempotent_id),探 create 端点是否吃纯 API 重放。
"""
import asyncio, json, os, sys, uuid, requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from playwright.async_api import async_playwright
from app.dysp.static import Request_pb2 as ReqProto, Response_pb2 as RespProto
from app.dysp.dy_apis.douyin_api import protobuf_to_dict

requests.packages.urllib3.disable_warnings()
PROFILE = os.path.abspath("data/browser_profile")
cap = {}  # url / headers / body / resp_body


def is_create(url: str) -> bool:
    return "/conversation/create" in url


async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE, headless=False,
            args=['--disable-blink-features=AutomationControlled'])
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        def on_req(req):
            if req.method == "POST" and req.post_data_buffer and is_create(req.url):
                if cap.get("body"):
                    return
                cap["url"] = req.url
                cap["headers"] = dict(req.headers)
                cap["body"] = bytes(req.post_data_buffer)
                print(f"\n[捕获 create] {req.url[:90]}", flush=True)
                print(f"  body len={len(cap['body'])}", flush=True)

        async def on_resp(resp):
            if is_create(resp.url) and cap.get("body") and "resp_body" not in cap:
                try:
                    cap["resp_body"] = await resp.body()
                    print(f"[捕获 create 响应] len={len(cap['resp_body'])}", flush=True)
                except Exception as e:
                    print(f"[响应抓取失败] {e}", flush=True)

        ctx.on("request", on_req)
        ctx.on("response", on_resp)
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
        print("[等待] 请找一个【从没私信过的人】,点他主页的「私信」。\n"
              "       若仅打开面板没触发 create,就给他发一条「1」(会同时触发 create+send)。", flush=True)
        for _ in range(360):
            if cap.get("body") and cap.get("resp_body"):
                break
            await asyncio.sleep(1)
        cookies = {c['name']: c['value'] for c in await ctx.cookies()}
        await ctx.close()

    if not cap.get("body"):
        print("[超时] 没抓到 create_conversation。退出。"); return

    # 落盘
    with open("data/_create_body.bin", "wb") as f:
        f.write(cap["body"])
    print("[落盘] data/_create_body.bin", flush=True)

    # ---- dump 请求体 ----
    print("\n=== create 请求体 ===")
    try:
        m = ReqProto.Request(); m.ParseFromString(cap["body"])
        d = protobuf_to_dict(m)
        print("top:", {k: d[k] for k in ("cmd", "auth_type", "biz", "access") if k in d})
        cv2 = d.get("body", {}).get("create_conversation_v2_body", {})
        print("create_conversation_v2_body:", json.dumps(cv2, ensure_ascii=False))
    except Exception as e:
        print(f"  请求体解析失败 {e}; raw[:80]={cap['body'][:80]!r}")

    # ---- dump 响应 ----
    print("\n=== create 响应 ===")
    if cap.get("resp_body"):
        try:
            pr = RespProto.Response(); pr.ParseFromString(cap["resp_body"])
            rd = protobuf_to_dict(pr)
            print("message =", rd.get("message"))
            rbody = rd.get("body", {})
            cv2r = rbody.get("create_conversation_v2_body", {})
            print("响应 body keys:", list(rbody.keys()))
            print("create_conversation_v2_body:", json.dumps(cv2r, ensure_ascii=False)[:600])
        except Exception as e:
            print(f"  响应解析失败 {e}; raw[:80]={cap['resp_body'][:80]!r}")
    else:
        print("  (未抓到响应)")

    # ---- 纯 API 幂等回放探针 ----
    print("\n=== 纯 API 幂等回放(原 body + 新 idempotent_id) ===")
    hdrs = {k: v for k, v in cap["headers"].items()
            if k.lower() not in ("content-length", "cookie", "host",
                                  ":authority", ":method", ":path", ":scheme")}
    try:
        m = ReqProto.Request(); m.ParseFromString(cap["body"])
        cv2 = m.body.create_conversation_v2_body
        cv2.idempotent_id = str(uuid.uuid4())
        body2 = m.SerializeToString()
        r = requests.post(cap["url"], headers=hdrs, cookies=cookies, data=body2, verify=False, timeout=20)
        try:
            pr = RespProto.Response(); pr.ParseFromString(r.content)
            rd = protobuf_to_dict(pr)
            print(f"HTTP {r.status_code} message={rd.get('message')!r}")
            cv2r = rd.get("body", {}).get("create_conversation_v2_body", {})
            if cv2r:
                print("回放拿到 conv:", json.dumps(cv2r, ensure_ascii=False)[:400])
                print("→ create 端点【吃纯 API 重放】✅")
            else:
                print("回放响应 body:", json.dumps(rd.get('body', {}), ensure_ascii=False)[:300])
        except Exception:
            print(f"HTTP {r.status_code} 非 protobuf: {r.content[:80]!r}")
    except Exception as e:
        print(f"  回放异常 {e}")


asyncio.run(main())
