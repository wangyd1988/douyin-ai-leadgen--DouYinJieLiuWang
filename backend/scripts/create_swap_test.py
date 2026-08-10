# -*- coding: utf-8 -*-
"""证最后一步:纯 API create_conversation 能否换 participants → 任意新 uid 造会话(2026-08-09)。
已证:create 端点吃纯 API 重放(改 idempotent_id 仍 OK,返回 conv 三件套)。
本脚本证:把 participants 换成【另一个 uid】,是否照样返回该 uid 的 conv。
能 → 生产管线全闭环:抓 1 次 create 模板 → 每个 lead 改 participants → send(已证跨目标)。

流程:
  1. 浏览器抓 1 次 create(给任意陌生人点私信/发1)→ 存 url/headers/body/cookies 到 data/_create_template.json
  2. 回放① 幂等(原 participants + 新 idempotent_id)→ 应 OK(基线)
  3. 回放② 换 uid:participants 换成另一个已知 uid → 应返回【该 uid】的 conv
判定②响应 conversation_id == 0:1:{myUid}:{换入uid} → 任意 uid 造会话通 ✅
"""
import asyncio, json, os, sys, uuid, requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from playwright.async_api import async_playwright
from app.dysp.static import Request_pb2 as ReqProto, Response_pb2 as RespProto
from app.dysp.dy_apis.douyin_api import protobuf_to_dict

requests.packages.urllib3.disable_warnings()
PROFILE = os.path.abspath("data/browser_profile")
TEMPLATE = "data/_create_template.json"
# 已知有效 uid 池(本会话早前验过),用作"换入"目标 —— 选与本次捕获不同的那个
UID_POOL = ["2000000000000000", "3000000000000000"]   # TODO: 替换为已知有效 uid
MY_UID = "1000000000000000"   # TODO: 替换为你的抖音 uid
cap = {}


async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE, headless=False,
            args=['--disable-blink-features=AutomationControlled'])
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        def on_req(req):
            if (req.method == "POST" and req.post_data_buffer
                    and "/conversation/create" in req.url and not cap):
                cap["url"] = req.url
                cap["headers"] = dict(req.headers)
                cap["body"] = bytes(req.post_data_buffer)
                print(f"\n[捕获 create] body len={len(cap['body'])}", flush=True)

        ctx.on("request", on_req)
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
        print("[等待] 请给一个【从没私信过的人】点「私信」(没触发就发条「1」)。", flush=True)
        for _ in range(360):
            if cap:
                break
            await asyncio.sleep(1)
        cookies = {c['name']: c['value'] for c in await ctx.cookies()}
        cap["cookies"] = cookies
        await ctx.close()

    if not cap:
        print("[超时] 没抓到 create。"); return

    # ---- 解析捕获体,定 myUid / captured uid / 换入 uid ----
    m = ReqProto.Request(); m.ParseFromString(cap["body"])
    cv2 = m.body.create_conversation_v2_body
    parts = [str(x) for x in cv2.participants]
    print(f"[ participants ] {parts}", flush=True)
    # myUid = 不在 UID_POOL 的那个 / 或与 MY_UID 一致
    captured_other = next((u for u in parts if u != MY_UID), parts[0])
    swap_uid = next((u for u in UID_POOL if u != captured_other), UID_POOL[0])
    print(f"[ 捕获目标 ] {captured_other}   [ 换入目标 ] {swap_uid}", flush=True)

    # ---- 落盘模板(以后纯 API 复用,免重抓) ----
    with open(TEMPLATE, "w") as f:
        json.dump({"url": cap["url"], "headers": cap["headers"],
                   "body_b64": cap["body"].hex(), "cookies": cookies}, f)
    print(f"[落盘] {TEMPLATE}", flush=True)

    hdrs = {k: v for k, v in cap["headers"].items()
            if k.lower() not in ("content-length", "cookie", "host",
                                  ":authority", ":method", ":path", ":scheme")}

    def post_create(body, label, expect_uid=None):
        r = requests.post(cap["url"], headers=hdrs, cookies=cookies, data=body, verify=False, timeout=20)
        try:
            pr = RespProto.Response(); pr.ParseFromString(r.content)
            rd = protobuf_to_dict(pr)
            msg = rd.get("message")
            infos = rd.get("body", {}).get("create_conversation_v2_body", {}).get("conversation_info_list", [])
            cid = infos[0].get("conversation_id") if infos else None
            print(f"[{label}] HTTP {r.status_code} message={msg!r} conv_id={cid}", flush=True)
            if expect_uid and cid:
                ok = cid.endswith(":" + expect_uid) or (f":{expect_uid}:" in cid)
                print(f"           conv 含换入 uid {expect_uid}? {'是 ✅' if ok else '否 ❌'}", flush=True)
            return msg, cid
        except Exception as e:
            print(f"[{label}] HTTP {r.status_code} 解析失败 {e}; raw={r.content[:60]!r}", flush=True)
            return None, None

    # ① 幂等基线
    m1 = ReqProto.Request(); m1.ParseFromString(cap["body"])
    m1.body.create_conversation_v2_body.idempotent_id = str(uuid.uuid4())
    post_create(m1.SerializeToString(), "①幂等基线")

    # ② 换 uid(关键):participants 换成 swap_uid
    m2 = ReqProto.Request(); m2.ParseFromString(cap["body"])
    del m2.body.create_conversation_v2_body.participants[:]
    m2.body.create_conversation_v2_body.participants.extend([int(swap_uid), int(MY_UID)])
    m2.body.create_conversation_v2_body.idempotent_id = str(uuid.uuid4())
    msg2, cid2 = post_create(m2.SerializeToString(), "②换uid", expect_uid=swap_uid)

    print("\n[判定]")
    if cid2 and (f":{swap_uid}:" in cid2 or cid2.endswith(":" + swap_uid)):
        print(f"  ② 返回 conv 含换入 uid {swap_uid} ✅ → 纯 API 可为【任意 uid】造会话")
        print("  生产管线全闭环:抓1次 create 模板 → 改 participants → send(跨目标已证)。")
    else:
        print(f"  ② 未返回换入 uid 的 conv(message={msg2!r})")
        print("  → bd-ticket 可能绑定 participants,或该 uid 不可造会话。看 message 判定。")


asyncio.run(main())
