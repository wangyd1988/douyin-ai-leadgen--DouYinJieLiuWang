# -*- coding: utf-8 -*-
"""探 send 的最小必要签名(2026-08-09)。已明:create 只要 cookie+body(无 bd-ticket/identity/a_bogus)。
send body 带 identity_security_token(_send_body.bin)。逐级测 send 需要哪些签名才能发出去:
  A 裸发   : 仅 protobuf 基础头 + cookie,无 bd-ticket/无 query    → 若 OK,send 也只要 cookie+body(含identity token)
  B +bd    : 加项目生成的 bd-ticket-guard-* 头(with_bd)
  C +ab    : 再加 a_bogus/msToken query(项目 generate_a_bogus)
conv 三件套先靠 create(改 _create_template 的 participants)现取。cookie 用今早自动抓的新鲜集。
"""
import json, os, sys, uuid, time, requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.dysp.static import Request_pb2 as Req, Response_pb2 as Resp
from app.dysp.dy_apis.douyin_api import protobuf_to_dict
from app.dysp.builder.header import HeaderBuilder, HeaderType
from app.services import dm_api
from app.dysp.utils.dy_util import generate_a_bogus, generate_msToken, splice_url

requests.packages.urllib3.disable_warnings()
tpl = json.load(open("data/_create_template.json"))
COOKIES = tpl["cookies"]                       # 新鲜 cookie(今早自动抓)
MY, PARTNER = 1000000000000000, 2000000000000000   # TODO: 替换为你的 uid / 测试目标 uid
SEND_URL = "https://imapi.douyin.com/v1/message/send"
CREATE_URL = tpl["url"].split('?')[0]          # 去掉 query(create 本就裸 URL)

auth = dm_api.load_auth()                       # web_protect 凭证(给 with_bd 用)


def post_create(body, label):
    r = requests.post(CREATE_URL, headers=bare_proto_headers(), cookies=COOKIES, data=body, verify=False, timeout=20)
    try:
        pr = Resp.Response(); pr.ParseFromString(r.content)
        rd = protobuf_to_dict(pr)
        infos = rd.get("body", {}).get("create_conversation_v2_body", {}).get("conversation_info_list", [])
        ci = infos[0] if infos else {}
        print(f"[{label}] HTTP {r.status_code} msg={rd.get('message')!r} conv={ci.get('conversation_id')}", flush=True)
        return ci
    except Exception as e:
        print(f"[{label}] 解析失败 {e} raw={r.content[:50]!r}", flush=True)
        return {}


def bare_proto_headers():
    h = HeaderBuilder.build(HeaderType.PROTOBUF).get()
    h['referer'] = 'https://www.douyin.com/'
    return h


def build_send_body(conv, text):
    """以 _send_body.bin 为骨架(保留 identity_security_token 等),换 conv 三件套+内容。"""
    m = Req.Request(); m.ParseFromString(open("data/_send_body.bin", "rb").read())
    smb = m.body.send_message_body
    smb.conversation_id = conv["conversation_id"]
    smb.conversation_short_id = int(conv["conversation_short_id"])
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


def post_send(body, headers, params, label):
    r = requests.post(SEND_URL, headers=headers, params=params, cookies=COOKIES,
                      data=body, verify=False, timeout=20)
    try:
        pr = Resp.Response(); pr.ParseFromString(r.content)
        msg = protobuf_to_dict(pr).get("message")
    except Exception:
        msg = f"<非protobuf {r.content[:40]!r}>"
    print(f"[{label}] HTTP {r.status_code} message={msg!r}", flush=True)
    return msg


def main():
    # 1) create 拿 conv 三件套(改 participants → PARTNER)
    mc = Req.Request(); mc.ParseFromString(bytes.fromhex(tpl["body_b64"]))
    del mc.body.create_conversation_v2_body.participants[:]
    mc.body.create_conversation_v2_body.participants.extend([PARTNER, MY])
    mc.body.create_conversation_v2_body.idempotent_id = str(uuid.uuid4())
    conv = post_create(mc.SerializeToString(), "create")
    if not conv or not conv.get("conversation_id"):
        print("[x] create 失败,无法继续测 send。"); return

    body = build_send_body(conv, "[签名探针] 最小签名测试请忽略")

    # A 裸发(无 bd-ticket, 无 query)
    hA = bare_proto_headers()
    mA = post_send(body, hA, None, "A裸发")
    if mA == "OK":
        print("\n[结论] A 裸发 = OK ✅ → send 也只需 cookie + body(含 identity_security_token),bd-ticket/a_bogus 全不需要")
        print("       → 整条管线仅 identity_security_token 需抓取(且会话级恒定),create/send body 全可离线生成!")
        return

    # B 加项目生成 bd-ticket
    hB = HeaderBuilder.build(HeaderType.PROTOBUF); hB.set_header('referer', 'https://www.douyin.com/')
    hB.with_bd('/v1/message/send', auth)
    mB = post_send(body, hB.get(), None, "B+bd-ticket")
    if mB == "OK":
        print("\n[结论] B +项目bd-ticket = OK ✅ → send 需 bd-ticket,但项目 with_bd 能生成有效值")
        print("       → identity_security_token 抓取 + bd-ticket 离线生成 = 全自动化可行")
        return

    # C 再加 a_bogus/msToken
    params = {'verifyFp': auth.cookie.get('s_v_web_id', ''), 'fp': auth.cookie.get('s_v_web_id', ''),
              'msToken': generate_msToken()}
    params['a_bogus'] = generate_a_bogus(splice_url(params))
    mC = post_send(body, hB.get(), params, "C+bd+abogus")
    print("\n[结论]")
    if mC == "OK":
        print("  C +bd-ticket +a_bogus = OK ✅ → send 需 bd-ticket+a_bogus,项目栈能生成 → 全自动可行")
    else:
        print(f"  A/B/C 全失败(最后={mC!r}) → send 的 bd-ticket/a_bogus 项目栈生成不被接受,")
        print("  或 identity_security_token 已随会话失效。send 仍需抓真实请求模板(路线B 半自动)。")


if __name__ == "__main__":
    main()
