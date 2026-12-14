# -*- coding: utf-8 -*-
"""抖音私信 API 直连(纯 API 模板重放,绕过浏览器 DOM 风控)。

已验证方案(见 memory/douyin-web-anticrawl-im.md):
  - create(造会话):仅需 cookie + auth_type=1 proto body,换 participants 即可给任意 uid 造会话。
  - send(发消息):需 bd-ticket + identity_security_token(无法离线生成,只能抓真实 send);
    抓一次真实 send 当模板,改 conv 三件套+内容即可跨目标批量重发(bd-ticket 不绑 body、identity 会话级恒定)。
  - 模板由 scripts/capture_dm_template.py 抓取(每 token 窗口手发 1 条)。

运行时:cookie + web_protect 凭证(本机登录态)→ 模板重放 → POST imapi.douyin.com。
凭证来自 backend/data/storage_state.json;模板来自 data/_create_template.json、_send_template.json。
"""
import json
import time
import uuid
from pathlib import Path
from typing import Optional, Tuple

import requests

from app.dysp.builder.auth import DouyinAuth
from app.dysp.builder.header import HeaderBuilder, HeaderType
from app.dysp.dy_apis.douyin_api import DouyinAPI, protobuf_to_dict
from app.dysp.static import Request_pb2 as ReqProto, Response_pb2 as RespProto

_DATA = Path(__file__).resolve().parents[2] / "data"
_STORAGE = _DATA / "storage_state.json"
_CREATE_TPL = _DATA / "_create_template.json"
_SEND_TPL = _DATA / "_send_template.json"
_KEY_PROTECT = "security-sdk/s_sdk_sign_data_key/web_protect"
_KEY_CRYPT = "security-sdk/s_sdk_crypt_sdk"

requests.packages.urllib3.disable_warnings()

_auth_cache: Optional[DouyinAuth] = None
_tpl_cache: Optional[dict] = None
_uid_cache: Optional[int] = None


def clear_auth_cache() -> None:
    """重新扫码登录或模板更新后清缓存，确保立即使用新凭证。"""
    global _auth_cache, _tpl_cache, _uid_cache
    _auth_cache = None
    _tpl_cache = None
    _uid_cache = None


def load_auth(force: bool = False) -> DouyinAuth:
    """从 storage_state.json 读 cookie + web_protect/crypt_sdk 凭证,构造 DouyinAuth。"""
    global _auth_cache
    if _auth_cache and not force:
        return _auth_cache

    data = json.loads(_STORAGE.read_text(encoding="utf-8"))
    cookies = {c["name"]: c["value"] for c in data.get("cookies", [])}
    web_protect_str = keys_str = None
    for o in data.get("origins", []):
        for item in o.get("localStorage", []):
            n = item.get("name", "")
            if n == _KEY_PROTECT:
                web_protect_str = item.get("value", "")
            elif n == _KEY_CRYPT:
                keys_str = item.get("value", "")
    if not web_protect_str:
        raise RuntimeError("storage_state.json 缺 web_protect 凭证(需重新登录抖音刷新登录态)")
    if not keys_str:
        raise RuntimeError("storage_state.json 缺 crypt_sdk 凭证")
    if "s_v_web_id" not in cookies:
        raise RuntimeError("storage_state.json 缺 s_v_web_id cookie")

    auth = DouyinAuth()
    auth.perepare_auth("", web_protect_str, keys_str)  # 注入 ticket/ts_sign/client_cert/private_key
    auth.cookie = cookies
    auth.cookie.pop("msToken", None)  # msToken 只在 query 携带,cookie 内去掉避免冲突
    auth.cookie_str = "; ".join(f"{k}={v}" for k, v in auth.cookie.items())
    _auth_cache = auth
    return auth


def get_my_uid() -> int:
    """获取本账号 uid(同时验证 cookie + www API a_bogus 签名是否可用)。"""
    return load_auth().get_uid()


def resolve_uid(profile_url_or_sec: str) -> Tuple[int, str]:
    """把主页链接或 sec_uid 解析成数字 uid。返回 (uid, nickname)。
    www /profile/other/ 走纯算 a_bogus；若仍 blocked，多半是登录态/账号被风控，
    建议重新登录刷新 storage_state.json。"""
    auth = load_auth()
    s = profile_url_or_sec.strip()
    from app.services import proxy_pool
    resp = DouyinAPI.get_user_info(auth, s, proxies=proxy_pool.get_requests_proxies())
    u = (resp or {}).get("user") or {}
    uid = u.get("uid")
    if not uid:
        status = (resp or {}).get("status_msg")
        if status == "blocked":
            raise RuntimeError("抖音风控拦截(/profile/other=blocked)：请在前端重新扫码登录刷新登录态后重试")
        raise RuntimeError(f"解析 uid 失败:{resp}")
    return int(uid), u.get("nickname", "")


# ---------------- 模板加载 ----------------
def load_dm_templates(force: bool = False) -> dict:
    """加载 create/send 模板(由 capture_dm_template.py 抓自真人浏览器)。
    返回 {create:{url,headers,body,cookies}, send:{...}, captured_at}。缺失抛 RuntimeError。"""
    global _tpl_cache
    if _tpl_cache and not force:
        return _tpl_cache
    if not (_CREATE_TPL.exists() and _SEND_TPL.exists()):
        raise RuntimeError(
            "私信模板缺失:请先运行 `python scripts/capture_dm_template.py \"<某主页URL>\"` "
            "抓取 create+send 模板(每 token 窗口一次,需手发 1 条消息)")
    c = json.loads(_CREATE_TPL.read_text("utf-8"))
    s = json.loads(_SEND_TPL.read_text("utf-8"))
    _tpl_cache = {
        "create": {"url": c["url"].split('?')[0], "headers": c["headers"],
                   "body": bytes.fromhex(c["body_b64"]), "cookies": c["cookies"]},
        "send": {"url": s["url"], "headers": s["headers"],
                 "body": bytes.fromhex(s["body_b64"]), "cookies": s["cookies"]},
        "captured_at": s.get("captured_at"),
    }
    return _tpl_cache


def _my_uid() -> int:
    """本账号 uid,优先从 send 模板 conversation_id 取(免 www 调用,与会话一致)。"""
    global _uid_cache
    if _uid_cache is not None:
        return _uid_cache
    tpl = load_dm_templates()
    m = ReqProto.Request(); m.ParseFromString(tpl["send"]["body"])
    uid = int(m.body.send_message_body.conversation_id.split(":")[2])  # 格式 0:1:{myUid}:{toUid}
    _uid_cache = uid
    return uid


def _clean_headers(h: dict) -> dict:
    """去掉 hop-by-hop / 伪头 / 由 requests 自管的头。"""
    drop = ("content-length", "cookie", "host", ":authority", ":method", ":path", ":scheme")
    return {k: v for k, v in h.items() if k.lower() not in drop}


# ---------------- create(纯 API, 离线 body) ----------------
def create_conversation(to_user_id: int) -> Tuple[str, int, str]:
    """建立/获取与 to_user_id 的私信会话(纯 API)。不发消息,对方无感知。
    基于 create 模板改 participants=[to_uid, my_uid] + 新 idempotent_id。
    返回 (conversation_id, conversation_short_id, ticket)。"""
    tpl = load_dm_templates()
    m = ReqProto.Request(); m.ParseFromString(tpl["create"]["body"])
    cv2 = m.body.create_conversation_v2_body
    del cv2.participants[:]
    cv2.participants.extend([int(to_user_id), _my_uid()])
    cv2.idempotent_id = str(uuid.uuid4())
    headers = HeaderBuilder.build(HeaderType.PROTOBUF).get()
    headers["referer"] = "https://www.douyin.com/"
    from app.services import proxy_pool
    r = requests.post(tpl["create"]["url"], headers=headers, cookies=tpl["create"]["cookies"],
                      data=m.SerializeToString(), proxies=proxy_pool.get_requests_proxies(),
                      verify=False, timeout=20)
    pr = RespProto.Response(); pr.ParseFromString(r.content)
    rd = protobuf_to_dict(pr)
    infos = rd.get("body", {}).get("create_conversation_v2_body", {}).get("conversation_info_list", [])
    if not infos:
        raise RuntimeError(f"create 未返回会话(message={rd.get('message')!r})——IM 频控或模板过期")
    info = infos[0]
    return info["conversation_id"], int(info["conversation_short_id"]), info["ticket"]


# ---------------- send(纯 API, 复用模板鉴权) ----------------
def send_message(to_user_id: int, content: str) -> Tuple[bool, str]:
    """对 to_user_id 发送一条真实私信(纯 API)。返回 (成功, 说明)。
    流程:create_conversation 取会话凭证 → 用 send 模板(含 bd-ticket + identity_security_token)
    改 conv 三件套 + 内容重发。陈旧检测:KICK / 非protobuf / session length → 提示重抓模板。"""
    try:
        tpl = load_dm_templates()
    except Exception as e:
        return False, str(e)
    try:
        conv_id, short_id, ticket = create_conversation(int(to_user_id))
    except Exception as e:
        return False, f"创建会话失败: {e}"

    m = ReqProto.Request(); m.ParseFromString(tpl["send"]["body"])
    smb = m.body.send_message_body
    smb.conversation_id = conv_id
    smb.conversation_short_id = short_id
    smb.ticket = ticket
    smb.content = json.dumps({"aweType": 700, "type": 0, "richTextInfos": [], "text": content},
                             ensure_ascii=False, separators=(',', ':'))
    cmid = str(uuid.uuid4())
    smb.client_message_id = cmid
    for ev in smb.ext:
        if ev.key == "s:client_message_id":
            ev.value = cmid
        if ev.key == "s:stime":
            ev.value = str(int(time.time() * 1000))
    # headers map(含 identity_security_*)与顶层 sig 留空、auth_type=1 原样保留

    try:
        from app.services import proxy_pool
        r = requests.post(tpl["send"]["url"], headers=_clean_headers(tpl["send"]["headers"]),
                          cookies=tpl["send"]["cookies"], data=m.SerializeToString(),
                          proxies=proxy_pool.get_requests_proxies(),
                          verify=False, timeout=20)
    except Exception as e:
        return False, f"发送请求异常: {type(e).__name__}"

    try:
        pr = RespProto.Response(); pr.ParseFromString(r.content)
        msg = protobuf_to_dict(pr).get("message")
    except Exception:
        msg = None

    if msg == "OK":
        return True, "OK"
    low = (msg or "").lower()
    if msg is None or "kick" in low:
        return False, "send 模板可能过期或被风控(KICK/非protobuf),请重跑 capture_dm_template.py"
    if "session length" in low:
        return False, "send 模板鉴权异常(session length),请重跑 capture_dm_template.py"
    return False, f"发送被拒(message={msg})——疑似 IM 频控,稍后重试或降速"


def template_status() -> dict:
    """模板就绪状态(供前端显示)。"""
    has_create, has_send, captured_at = _CREATE_TPL.exists(), _SEND_TPL.exists(), None
    my_uid = None
    if has_send:
        try:
            s = json.loads(_SEND_TPL.read_text("utf-8"))
            captured_at = s.get("captured_at")
            m = ReqProto.Request(); m.ParseFromString(bytes.fromhex(s["body_b64"]))
            my_uid = int(m.body.send_message_body.conversation_id.split(":")[2])
        except Exception:
            pass
    days_old = None
    if captured_at:
        days_old = round((time.time() - captured_at) / 86400, 2)
    return {"has_create": has_create, "has_send": has_send,
            "ready": has_create and has_send, "captured_at": captured_at,
            "days_old": days_old, "my_uid": my_uid}


if __name__ == "__main__":
    import sys
    # CLI 自检:模板状态 + create(不发消息)。
    st = template_status()
    print(f"[模板] create={st['has_create']} send={st['has_send']} my_uid={st['my_uid']} days_old={st['days_old']}")
    if not st["ready"]:
        print("[!] 模板缺失,请先抓取(见上)。"); sys.exit(1)
    target = int(sys.argv[1]) if len(sys.argv) > 1 else _my_uid()  # 默认自发会话
    print(f"[create] target={target} 不发消息 ...")
    cid, sid, tk = create_conversation(target)
    print(f"  OK conversation_id={cid} short_id={sid} ticket={tk[:20]}...")
