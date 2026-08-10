# -*- coding: utf-8 -*-
"""验证新 douyin_scraper（纯 HTTP）四条路径：搜索/作者/评论/视频页。
全程不应弹出浏览器窗口。不写数据库。
"""
import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # backend/
from app.services import douyin_scraper

AUTHOR_URL = "https://www.douyin.com/user/MS4wLjABAAAAK7O2Sy7-Kerm67FRMnMfDmvHP1JxY103-gKrqkrskVA"
VIDEO_URL = "https://www.douyin.com/video/7387340708023110921"


async def main():
    print("== ① search_videos（纯HTTP，cookie 已 warm-up）==")
    vs = await douyin_scraper.search_videos("<你的行业关键词>", 3)  # TODO: 替换搜索词
    print(f"  返回 {len(vs)} 个视频:", [(v["aweme_id"], v["title"][:22]) for v in vs])

    print("\n== ② get_author_videos（纯HTTP）==")
    av = await douyin_scraper.get_author_videos(AUTHOR_URL, 2)
    print(f"  返回 {len(av)} 个作品:", [(v["aweme_id"], v["title"][:22]) for v in av])

    print("\n== ③ mine_comments（纯HTTP，分页）==")
    cs = await douyin_scraper.mine_comments("7387340708023110921", 12)
    print(f"  返回 {len(cs)} 条评论:", [(c["nickname"], c["text"][:18]) for c in cs[:4]])

    print("\n== ④ scrape_video_page（纯HTTP，详情+评论）==")
    data = await douyin_scraper.scrape_video_page(VIDEO_URL, 10)
    v = data["video"]
    print(f"  视频 aweme={v['aweme_id']} | {v['author_nickname']} | {v['title'][:24]}")
    print(f"  评论 {len(data['comments'])} 条")


asyncio.run(main())
