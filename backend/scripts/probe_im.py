# -*- coding: utf-8 -*-
"""单次 IM 频控探测：对 3 个全新 uid 做 create-only（不发消息，不骚扰真人），
报告抖音 IM 风控是否已解除。可随时手动运行：PYTHONPATH=. python scripts/probe_im.py"""
import sys
import requests

from app.services import dm_api
from app.dysp.dy_apis.douyin_api import protobuf_to_dict
from app.dysp.builder.header import HeaderBuilder, HeaderType
from app.dysp.builder.proto import ProtoBuilder
from app.dysp.static import Response_pb2 as ResponseProto

requests.packages.urllib3.disable_warnings()

# 3 个全新 uid（此前 create 全因风控返回 INVALID_REQUEST，从未成功建会话）→ 干净探测样本
# TODO: 替换为你自己的测试 uid 列表
FRESH_UIDS = [1000000000000000, 2000000000000000, 3000000000000000]


def probe() -> int:
    auth = dm_api.load_auth(force=True)
    my = auth.get_uid()
    print(f"[probe] 本账号 uid={my}，对 {len(FRESH_UIDS)} 个全新目标 create-only（不发消息）")
    results = []
    for uid in FRESH_UIDS:
        rp = ProtoBuilder.build_create_conversation_request(auth, uid, my)
        h = HeaderBuilder().build(HeaderType.PROTOBUF)
        h.set_header("referer", "https://www.douyin.com/")
        r = requests.post("https://imapi.douyin.com/v2/conversation/create",
                          headers=h.get(), cookies=auth.cookie,
                          data=rp.SerializeToString(), verify=False)
        try:
            p = ResponseProto.Response(); p.ParseFromString(r.content); d = protobuf_to_dict(p)
            ok = bool(d.get("body", {}).get("create_conversation_v2_body"))
            results.append((uid, d.get("message"), ok))
        except Exception:
            results.append((uid, "PARSE_FAIL", False))
    n_ok = sum(1 for _, _, ok in results if ok)
    print("=" * 52)
    print(f"IM 频控探测：{n_ok}/{len(FRESH_UIDS)} 成功")
    for uid, msg, ok in results:
        print(f"  uid={uid}: {'✓ 风控已解除' if ok else '✗ 仍被拒'} (server msg={msg})")
    print(">>> 风控已解除，可真实发送私信" if n_ok > 0 else ">>> 风控仍有效，IM 接口继续被拒（再等或换小号）")
    return n_ok


if __name__ == "__main__":
    sys.exit(0 if probe() > 0 else 1)
