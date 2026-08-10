# -*- coding: utf-8 -*-
"""测 A:换目标(新会话)发私信 —— 唯一未验证环节(2026-08-09)。
已证:同一会话内纯 API 改内容重发 = OK(bd-ticket 不绑 body 字节、identity_security_token 可复用)。
本脚本证:**抓到给 A 的 send 请求后,能否用 A 的鉴权头(identity_security_token + bd-ticket-* )
往【另一个不同的人 B】的会话发新消息?** 能发 → 换目标通,纯 API 截流管线最后一块拼齐。

流程:
  1. 浏览器抓 2 个 /send,要求 conversation_id 不同(即给两个不同的人各发一条)→ cap_A / cap_B
  2. 对比 A/B 的 bd-ticket 头与 identity_security_token 是否一致(判定绑定粒度)
  3. 回放:
     ① B-control  : B 的会话三件套 + 新内容,用 B 自己的头   → 应 OK(基线,证 B 抓取有效)
     ② A→B (关键) : B 的会话三件套 + 新内容,用 A 的头+URL   → OK = 换目标通 ✅
     ③(仅②失败)A头混B壳: B 的会话+URL,仅 bd-ticket/identity 用 A → 隔离哪个头绑定目标
"""
import asyncio, json, os, sys, time, uuid, requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/ 可导入
from playwright.async_api import async_playwright
from app.dysp.static import Request_pb2 as ReqProto, Response_pb2 as RespProto
from app.dysp.dy_apis.douyin_api import protobuf_to_dict

requests.packages.urllib3.disable_warnings()
PROFILE = os.path.abspath("data/browser_profile")
TARGETS = []  # [{url,headers,body,conv_id,short_id,ticket}]
NEED = 2


def parse_send(body: bytes):
    m = ReqProto.Request(); m.ParseFromString(body)
    smb = m.body.send_message_body
    return {
        "conv_id": smb.conversation_id,
        "short_id": smb.conversation_short_id,
        "ticket": smb.ticket,
    }


def rewrite_body(template_body: bytes, conv: dict, text: str) -> bytes:
    """以 template_body 为骨架,换会话三件套 + 新内容/client_message_id/stime,重序列化。"""
    m = ReqProto.Request(); m.ParseFromString(template_body)
    smb = m.body.send_message_body
    smb.conversation_id = conv["conv_id"]
    smb.conversation_short_id = conv["short_id"]
    smb.ticket = conv["ticket"]
    smb.content = json.dumps({"aweType": 700, "type": 0, "richTextInfos": [], "text": text},
                             ensure_ascii=False, separators=(',', ':'))
    cmid = str(uuid.uuid4())
    smb.client_message_id = cmid
    for ev in smb.ext:
        if ev.key == "s:client_message_id":
            ev.value = cmid
        if ev.key == "s:stime":
            ev.value = str(int(time.time() * 1000))
    return m.SerializeToString()


def clean_headers(hdrs: dict) -> dict:
    return {k: v for k, v in hdrs.items()
            if k.lower() not in ("content-length", "cookie", "host",
                                  ":authority", ":method", ":path", ":scheme")}


def post(url, hdrs, cookies, body, label):
    try:
        r = requests.post(url, headers=hdrs, cookies=cookies, data=body, verify=False, timeout=20)
    except Exception as e:
        print(f"[{label}] 请求异常 {e}"); return None
    try:
        pr = RespProto.Response(); pr.ParseFromString(r.content)
        msg = protobuf_to_dict(pr).get('message')
    except Exception:
        msg = f"<非protobuf {r.content[:40]!r}>"
    print(f"[{label}] HTTP {r.status_code} message={msg!r}", flush=True)
    return msg


async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE, headless=False,
            args=['--disable-blink-features=AutomationControlled'])
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        seen = set()

        def on_req(req):
            if req.method == "POST" and req.post_data_buffer \
                    and req.url.split('?')[0].rsplit('/', 1)[-1] == "send":
                body = bytes(req.post_data_buffer)
                try:
                    info = parse_send(body)
                except Exception:
                    return
                cid = info["conv_id"]
                if cid in seen:
                    return
                seen.add(cid)
                TARGETS.append({"url": req.url, "headers": dict(req.headers), "body": body, **info})
                print(f"\n[捕获 目标{len(TARGETS)}] conv_id={cid}  short_id={info['short_id']}", flush=True)
                if len(TARGETS) < NEED:
                    print(f"[等待] 还差 {NEED - len(TARGETS)} 个目标 —— 请给【另一个不同的人】发一条私信", flush=True)

        ctx.on("request", on_req)
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
        print(f"[等待] 请给【{NEED} 个不同的人】各手动发一条私信(内容随便,如 '1')。", flush=True)
        for _ in range(360):
            if len(TARGETS) >= NEED:
                break
            await asyncio.sleep(1)
        cookies = {c['name']: c['value'] for c in await ctx.cookies()}
        await ctx.close()

    if len(TARGETS) < NEED:
        print(f"[超时] 只抓到 {len(TARGETS)} 个不同目标,需要 {NEED} 个。退出。")
        return

    A, B = TARGETS[0], TARGETS[1]
    hdrA, hdrB = clean_headers(A["headers"]), clean_headers(B["headers"])

    # ---- 头对比:bd-ticket 与 identity_security_token 绑定粒度 ----
    print("\n=== 头对比 (A vs B) ===")
    keys = sorted(set(hdrA) | set(hdrB))
    bd_keys = [k for k in keys if k.lower().startswith("bd-ticket")]
    for k in bd_keys + ["identity_security_token"]:
        va, vb = hdrA.get(k, "<无>"), hdrB.get(k, "<无>")
        print(f"  {k}: {'相同' if va == vb else '不同'}")
        if va != vb:
            print(f"      A={va[:70]}")
            print(f"      B={vb[:70]}")

    # ---- ① B-control: B 的会话 + B 的头(基线) ----
    print("\n=== 回放 ===")
    bodyB = rewrite_body(B["body"], B, "[测A] B-control 这条用B自己的头")
    post(B["url"], hdrB, cookies, bodyB, "①B-control")
    time.sleep(8)

    # ---- ② A→B: B 的会话三件套 + 新内容,用 A 的头 + A 的 URL ----
    bodyAB = rewrite_body(B["body"], B, "[测A] A头发给B 换目标测试")
    m2 = post(A["url"], hdrA, cookies, bodyAB, "②A→B(关键)")

    # ---- ③ 仅②失败时:隔离哪个头绑定 ----
    if m2 != "OK":
        time.sleep(8)
        mix = dict(hdrB)  # B 的壳
        for k in bd_keys:           # bd-ticket 头换成 A 的
            if k in hdrA:
                mix[k] = hdrA[k]
        if "identity_security_token" in hdrA:
            mix["identity_security_token"] = hdrA["identity_security_token"]
        bodyAB2 = rewrite_body(B["body"], B, "[测A] A头混B壳 隔离测试")
        post(B["url"], mix, cookies, bodyAB2, "③A头混B壳")

    # ---- 判定 ----
    print("\n[判定]")
    if m2 == "OK":
        print("  ② A→B = OK ✅  → identity_security_token + bd-ticket【不绑定目标会话】")
        print("  结论:抓一次真人 send 当模板,即可纯 API 改 conv 三件套+内容 发给任意目标。")
        print("  生产管线最后一块拼齐:浏览器抓1次 → 每个 lead 改 conv+content 重发。")
    else:
        print("  ② A→B ≠ OK  → 鉴权头可能绑定目标/会话。看 ③ 结果:")
        print("    ③ OK  → 只是 URL/a_bogus 绑定,换目标需用各目标自己的 URL(仍可纯 API,只是 URL 要对)")
        print("    ③ 也败 → bd-ticket 或 identity_security_token 绑定会话,换目标需重新抓/生成")


asyncio.run(main())
