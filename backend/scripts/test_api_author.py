# -*- coding: utf-8 -*-
"""纯 HTTP 探针：不走浏览器，验证 DouyinAPI 能否纯 requests 采集
  作者作品 / 关键词搜索 / 评论 —— 全程不弹窗。
用法：.venv/bin/python scripts/test_api_author.py
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/ 可导入
from app.services.dm_api import load_auth
from app.dysp.dy_apis.douyin_api import DouyinAPI

AUTHOR_URL = "https://www.douyin.com/user/MS4wLjABAAAAK7O2Sy7-Kerm67FRMnMfDmvHP1JxY103-gKrqkrskVA"
VIDEO_URL = "https://www.douyin.com/video/7387340708023110921"

print("== 0) 构造 auth（纯 cookie，不开浏览器）==")
auth = load_auth()
print(f"  cookie 数: {len(auth.cookie)} | s_v_web_id: {bool(auth.cookie.get('s_v_web_id'))}")
try:
    print("  get_my_uid =", auth.get_uid(), "（验证 www + a_bogus）")
except Exception as e:
    print("  get_my_uid 失败:", repr(e))

print("\n== 1) 作者作品 get_user_work_info（纯 HTTP）==")
res = DouyinAPI.get_user_work_info(auth, AUTHOR_URL, "0")
works = res.get("aweme_list") or []
print(f"  本页作品: {len(works)} | has_more: {res.get('has_more')}")
for w in works[:3]:
    print(f"    - {w.get('aweme_id')} | {(w.get('desc') or '')[:36]}")

print("\n== 2) 关键词搜索 search_general_work（纯 HTTP，风控最严）==")
try:
    sres = DouyinAPI.search_general_work(auth, "<你的行业关键词>", sort_type="0", publish_time="0", offset="0")  # TODO: 替换搜索词
    print("  顶层 keys:", list(sres.keys())[:12])
    data = sres.get("data") or []
    vids = [d for d in data if isinstance(d, dict) and (d.get("aweme_info") or d.get("type") == 1 or "aweme_info" in d)]
    print(f"  data 条目: {len(data)} | 含视频(aweme_info): {len([d for d in data if isinstance(d,dict) and d.get('aweme_info')])}")
    for d in data[:3]:
        a = (d.get("aweme_info") or {}) if isinstance(d, dict) else {}
        if a:
            print(f"    - {a.get('aweme_id')} | {((a.get('desc') or '')[:36])}")
    if not data:
        print("  ⚠️ 搜索无数据。片段:", str(sres)[:300])
except Exception as e:
    print("  搜索异常:", repr(e))

print("\n== 3) 作品评论 get_work_out_comment（纯 HTTP）==")
try:
    cres = DouyinAPI.get_work_out_comment(auth, VIDEO_URL, "0")
    comments = cres.get("comments") or []
    print(f"  本页评论: {len(comments)} | has_more: {cres.get('has_more')}")
    for c in comments[:3]:
        u = c.get("user") or {}
        print(f"    - {u.get('nickname')} | {(c.get('text') or '')[:36]}")
    if not comments:
        print("  ⚠️ 评论为空。片段:", str(cres)[:300])
except Exception as e:
    print("  评论异常:", repr(e))
