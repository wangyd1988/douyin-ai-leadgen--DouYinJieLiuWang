import helpers  # noqa: F401  必须先于 app.* 导入，隔离临时数据库

import unittest
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import Comment, Lead, RunLog, Video
from app.routers import comments, dashboard, leads, videos


def _client():
    app = FastAPI()
    app.include_router(leads.router)
    app.include_router(dashboard.router)
    app.include_router(comments.router)
    app.include_router(videos.router)
    return TestClient(app)


class LeadsApiTest(unittest.TestCase):
    def setUp(self):
        self.engine = helpers.reset_db()
        self.client = _client()
        with Session(self.engine) as s:
            for i in range(3):
                s.add(Lead(sec_uid=f"s{i}", nickname=f"n{i}",
                           intent_score=90 - i, intent_level="高" if i == 0 else "中",
                           status="待处理"))
            s.commit()

    def test_list_paged_and_bounds(self):
        r = self.client.get("/api/leads", params={"paged": True, "limit": 2, "offset": 0})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["total"], 3)
        self.assertEqual(len(r.json()["items"]), 2)
        for params in ({"limit": 0}, {"limit": 1001}, {"offset": -1},
                       {"q": "x" * 201}, {"group_id": 0}):
            self.assertEqual(self.client.get("/api/leads", params=params).status_code,
                             422, params)

    def test_ignore_block_note_404_and_success(self):
        for path in ("/api/leads/9999/ignore", "/api/leads/9999/block"):
            self.assertEqual(self.client.post(path).status_code, 404)
        self.assertEqual(
            self.client.post("/api/leads/9999/note", json={"note": "hi"}).status_code, 404)

        self.assertEqual(self.client.post("/api/leads/1/ignore").json(), {"ok": True})
        self.assertEqual(self.client.post("/api/leads/2/block").json(), {"ok": True})
        self.assertEqual(
            self.client.post("/api/leads/3/note", json={"note": "已电话沟通"}).json(),
            {"ok": True})
        with Session(self.engine) as s:
            self.assertEqual(s.get(Lead, 1).status, "已忽略")
            self.assertEqual(s.get(Lead, 2).status, "黑名单")
            self.assertEqual(s.get(Lead, 3).note, "已电话沟通")

    def test_note_validation(self):
        self.assertEqual(
            self.client.post("/api/leads/1/note", json={"note": "x" * 2001}).status_code, 422)
        self.assertEqual(
            self.client.post("/api/leads/1/note", json={"note": 123}).status_code, 422)


class DashboardApiTest(unittest.TestCase):
    def setUp(self):
        self.engine = helpers.reset_db()
        self.client = _client()
        now = datetime.now(timezone.utc)
        with Session(self.engine) as s:
            s.add(Video(aweme_id="1", status="待筛选", collected_at=now))
            s.add(Video(aweme_id="2", status="监控中", collected_at=now))
            s.add(Lead(sec_uid="a", intent_level="高", collected_at=now))
            s.add(Lead(sec_uid="b", intent_level="低",
                       collected_at=now - timedelta(days=3)))
            for i in range(3):
                s.add(RunLog(level="info", message=f"m{i}",
                             created_at=now + timedelta(seconds=i)))
            s.commit()

    def test_stats_counts(self):
        r = self.client.get("/api/dashboard/stats")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["pending_videos"], 1)
        self.assertEqual(body["monitoring_videos"], 1)
        self.assertEqual(body["total_leads"], 2)
        self.assertEqual(body["high_leads"], 1)
        self.assertEqual(body["level_dist"]["高"], 1)
        self.assertEqual(body["level_dist"]["低"], 1)
        self.assertIn("daily_dm_cap", body)
        self.assertIn("cooldown", body)

    def test_logs_bounds_and_order(self):
        for params in ({"limit": 0}, {"limit": 501}):
            self.assertEqual(
                self.client.get("/api/dashboard/logs", params=params).status_code, 422)
        r = self.client.get("/api/dashboard/logs", params={"limit": 2})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["message"] for x in r.json()], ["m1", "m2"])


if __name__ == "__main__":
    unittest.main()


class CommentsVideosBoundsTest(unittest.TestCase):
    def setUp(self):
        self.engine = helpers.reset_db()
        self.client = _client()
        with Session(self.engine) as s:
            s.add(Comment(cid="c1", text="hi", sec_uid="sec1"))
            s.commit()

    def test_pagination_bounds(self):
        for path in ("/api/comments", "/api/videos"):
            self.assertEqual(self.client.get(path, params={"limit": 0}).status_code, 422)
            self.assertEqual(self.client.get(path, params={"limit": 1001}).status_code, 422)
            self.assertEqual(self.client.get(path).status_code, 200)

    def test_mark_competitor_404_and_validation(self):
        self.assertEqual(self.client.post(
            "/api/comments/9999/competitor", json={"is_competitor": True}).status_code, 404)
        self.assertEqual(self.client.post(
            "/api/comments/1/competitor", json={"is_competitor": "yes-please"}).status_code, 422)
        self.assertEqual(self.client.post(
            "/api/comments/1/competitor", json={"is_competitor": True}).json(), {"ok": True})
