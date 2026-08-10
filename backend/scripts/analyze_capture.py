# -*- coding: utf-8 -*-
"""分析 im_capture.jsonl：把真人发送的 message/send 请求(及 conversation 相关)的
完整 headers + 解析后的 protobuf body 打印出来，供与本项目代码生成请求对比找缺失字段。"""
import json
import sys
from pathlib import Path

CAP = Path(__file__).resolve().parents[1] / "data" / "im_capture.jsonl"

# 我代码里 send_msg 实际设置的 header 键（HeaderType.PROTOBUF + referer）
OUR_SEND_HEADERS = {
    "user-agent", "cache-control", "pragma", "sec-ch-ua", "sec-ch-ua-mobile",
    "sec-ch-ua-platform", "sec-fetch-dest", "sec-fetch-mode", "sec-fetch-site",
    "priority", "accept-language", "accept", "content-type", "referer"
}


def main():
    if not CAP.exists():
        print("无捕获文件"); return
    rows = [json.loads(l) for l in CAP.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"共捕获 {len(rows)} 条事件\n")

    # 找 message/send 请求
    sends = [r for r in rows if r.get("dir") == "REQ" and "message/send" in r.get("url", "")]
    convo = [r for r in rows if r.get("dir") == "REQ" and "conversation" in r.get("url", "")]
    print(f"message/send 请求数: {len(sends)} | conversation 请求数: {len(convo)}\n")

    for kind, items in [("message/send", sends), ("conversation", convo)]:
        for r in items:
            print("=" * 70)
            print(f"[{kind}] {r.get('method')} {r.get('url')}")
            print("--- 完整请求头 ---")
            h = r.get("headers", {})
            for k in sorted(h):
                v = h[k]
                mark = "" if k.lower() in OUR_SEND_HEADERS else "  <<<< 我代码没发这个!"
                print(f"  {k}: {v[:90]}{mark}")
            print(f"\n--- 查询参数(url) ---\n  {r.get('url','').split('?',1)[-1] if '?' in r.get('url','') else '(无)'}")
            pp = r.get("post_parsed")
            if pp:
                print(f"\n--- protobuf body 解析 ---")
                print(json.dumps(pp, ensure_ascii=False, indent=2)[:1500])
            print()


if __name__ == "__main__":
    main()
