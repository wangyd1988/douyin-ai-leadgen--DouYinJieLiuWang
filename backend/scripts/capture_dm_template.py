# -*- coding: utf-8 -*-
"""抓取私信模板(每 token 窗口跑一次)。合并 auto_capture + capture_and_send:
  ① 自动点「私信」抓 create 模板 → data/_create_template.json   (0 人手)
  ② 等用户手发 1 条消息 抓 send 模板 → data/_send_template.json (1 人手)
  ③ 自检:用抓到的模板纯 API 跑 create(自发会话)+send,确认 message=='OK'
用法:python scripts/capture_dm_template.py "<某主页URL>"  (或写 data/target_profile.txt)
依据:本会话已验证 create 仅需 cookie+body、send 需 bd-ticket+identity_security_token 且可跨目标复用。
"""
import asyncio, json, os, sys, time, uuid, requests
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/ 可导入
from playwright.async_api import async_playwright
from app.dysp.static import Request_pb2 as Req, Response_pb2 as Resp
from app.dysp.dy_apis.douyin_api import protobuf_to_dict
from app.dysp.builder.header import HeaderBuilder, HeaderType

requests.packages.urllib3.disable_warnings()
PROFILE = os.path.abspath("data/browser_profile")
CREATE_JSON = Path(os.path.abspath("data/_create_template.json"))
SEND_JSON = Path(os.path.abspath("data/_send_template.json"))
cap = {}  # create / send → {url, headers, body, cookies}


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
        print("[需输入] 把一个主页 URL 作为参数,或写 data/target_profile.txt。")
        print("         例: https://www.douyin.com/user/MS4wLjAB...")
        return
    print(f"[目标主页] {url}\n", flush=True)

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE, headless=False,
            args=['--disable-blink-features=AutomationControlled'])
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        imapi_seen = []

        def on_req(req):
            if "imapi.douyin.com" not in req.url or req.method != "POST" or not req.post_data_buffer:
                return
            ep = req.url.split('?')[0].rsplit('/', 1)[-1]
            if ep == "create" and "create" not in cap:
                cap["create"] = {"url": req.url, "headers": dict(req.headers),
                                 "body": bytes(req.post_data_buffer)}
                print(f"[✓ 抓到 create 模板] len={len(cap['create']['body'])}", flush=True)
                print("[等待] 请给【任何人】手发一条私信(内容随便),用来抓 send 模板。", flush=True)
            elif ep == "send" and "send" not in cap:
                cap["send"] = {"url": req.url, "headers": dict(req.headers),
                               "body": bytes(req.post_data_buffer)}
                print(f"[✓ 抓到 send 模板] len={len(cap['send']['body'])}", flush=True)
            if ep not in imapi_seen:
                imapi_seen.append(ep)

        ctx.on("request", on_req)

        # ① 自动点「私信」抓 create
        await page.goto(url, wait_until="domcontentloaded")
        await asyncio.sleep(3)
        for sel in ['[data-e2e="user-detail-message-button"]', '[data-e2e*="message"]',
                    'button:has-text("私信")']:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=5000)
                    print(f"[点击私信] {sel}", flush=True)
                    break
            except Exception:
                continue
        else:
            try:
                loc = page.get_by_text("私信", exact=True).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=5000)
                    print("[点击私信] get_by_text", flush=True)
            except Exception:
                print("[!] 没找到可见「私信」按钮 —— 若已抓到 create 可忽略,否则换个主页URL重试。", flush=True)

        # ② 等用户手发 1 条
        print("\n>>> 现在去浏览器手发一条私信 <<<\n", flush=True)
        for _ in range(600):
            if "create" in cap and "send" in cap:
                break
            await asyncio.sleep(1)

        cookies = {c['name']: c['value'] for c in await ctx.cookies()}
        if "create" in cap:
            cap["create"]["cookies"] = cookies
        if "send" in cap:
            cap["send"]["cookies"] = cookies
        await ctx.close()

    # 落盘:抓到哪个存哪个;create 可沿用历史(只要 send 本次抓到就能用)
    if "create" in cap:
        _save(CREATE_JSON, cap["create"]); print(f"[落盘] {CREATE_JSON}", flush=True)
    else:
        msg = "\n[提示] 本次未抓到 create(可能该用户已有会话→走 init 而非 create)。"
        msg += " 沿用已有 _create_template.json。" if CREATE_JSON.exists() \
            else " 且无历史 create 模板——请换个从没私信过的人重试。"
        print(msg, flush=True)
    if "send" not in cap:
        print(f"\n[超时] 没抓到 send 模板。请确实发出一条消息后重跑。imapi 见过: {imapi_seen}")
        return
    _save(SEND_JSON, cap["send"]); print(f"[落盘] {SEND_JSON}\n", flush=True)

    # ③ 自检:用磁盘上两个模板纯 API create(自发会话)+send
    if CREATE_JSON.exists() and SEND_JSON.exists():
        self_check()
    else:
        print("[提示] create 模板缺失,无法自检;补齐后再跑。")


def _save(path, c):
    with open(path, "w") as f:
        json.dump({"url": c["url"], "headers": c["headers"],
                   "body_b64": c["body"].hex(), "cookies": c["cookies"],
                   "captured_at": int(time.time())}, f)


def _clean_headers(h):
    return {k: v for k, v in h.items()
            if k.lower() not in ("content-length", "cookie", "host",
                                  ":authority", ":method", ":path", ":scheme")}


def self_check():
    """用抓到的模板纯 API 跑一次 create(自发会话)+send,验证模板可用。"""
    c = json.load(open(CREATE_JSON))
    s = json.load(open(SEND_JSON))
    cbody = bytes.fromhex(c["body_b64"]); sbody = bytes.fromhex(s["body_b64"])
    cookies = s["cookies"]  # 与 send 同会话

    # my_uid:从 send 模板 conversation_id 取(格式 0:1:{myUid}:{toUid})
    ms = Req.Request(); ms.ParseFromString(sbody)
    my_uid = int(ms.body.send_message_body.conversation_id.split(":")[2])
    print(f"[自检] my_uid={my_uid}", flush=True)

    # create 自发会话(participants=[my,my])
    mc = Req.Request(); mc.ParseFromString(cbody)
    del mc.body.create_conversation_v2_body.participants[:]
    mc.body.create_conversation_v2_body.participants.extend([my_uid, my_uid])
    mc.body.create_conversation_v2_body.idempotent_id = str(uuid.uuid4())
    hdrs = HeaderBuilder.build(HeaderType.PROTOBUF).get(); hdrs["referer"] = "https://www.douyin.com/"
    try:
        r = requests.post(c["url"].split('?')[0], headers=hdrs, cookies=cookies,
                          data=mc.SerializeToString(), verify=False, timeout=20)
        pr = Resp.Response(); pr.ParseFromString(r.content)
        rd = protobuf_to_dict(pr)
        info = rd.get("body", {}).get("create_conversation_v2_body", {}).get("conversation_info_list", [{}])[0]
        print(f"[自检 create] msg={rd.get('message')!r} conv={info.get('conversation_id')}", flush=True)
        if not info.get("conversation_id"):
            print("[自检] create 未返回会话,模板可能有问题。"); return
    except Exception as e:
        print(f"[自检] create 异常 {e}"); return

    # send 到该自发会话
    smb = ms.body.send_message_body
    smb.conversation_id = info["conversation_id"]
    smb.conversation_short_id = int(info["conversation_short_id"])
    smb.ticket = info["ticket"]
    smb.content = json.dumps({"aweType": 700, "type": 0, "richTextInfos": [], "text": "[模板自检] OK"},
                             ensure_ascii=False, separators=(',', ':'))
    cmid = str(uuid.uuid4())
    smb.client_message_id = cmid
    for ev in smb.ext:
        if ev.key == "s:client_message_id":
            ev.value = cmid
        if ev.key == "s:stime":
            ev.value = str(int(time.time() * 1000))
    try:
        r = requests.post(s["url"], headers=_clean_headers(s["headers"]), cookies=cookies,
                          data=ms.SerializeToString(), verify=False, timeout=20)
        pr = Resp.Response(); pr.ParseFromString(r.content)
        msg = protobuf_to_dict(pr).get("message")
        print(f"[自检 send] HTTP {r.status_code} message={msg!r}", flush=True)
        if msg == "OK":
            print("\n[✅ 模板自检通过] create+send 均可用。可去 /api/dm/send 批量发送。")
        else:
            print(f"\n[⚠ send 非 OK] message={msg!r} —— 模板可能需重抓,或会话频控。")
    except Exception as e:
        print(f"[自检] send 异常 {e}")


asyncio.run(main())
