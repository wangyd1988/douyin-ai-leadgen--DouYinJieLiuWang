import helpers  # noqa: F401  必须先于 app.* 导入，隔离临时数据库

import unittest
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from app.models import BroadcastLog, DMLog, SystemSetting, Video
from app.services import safety_guard


class SafetyGuardTest(unittest.TestCase):
    def setUp(self):
        self.engine = helpers.reset_db()
        safety_guard.reset_runtime_guards()

    def _seed_settings(self, rows):
        with Session(self.engine) as s:
            for k, v in rows.items():
                s.add(SystemSetting(key=k, value=v))
            s.commit()

    def test_read_settings_map_only_safety_keys(self):
        self._seed_settings({
            "ai_api_key": "secret-should-not-be-read",
            "product_name": "x",
            "safety_daily_dm_cap": "7",
        })
        m = safety_guard._read_settings_map()
        self.assertEqual(m, {"safety_daily_dm_cap": "7"})

    def test_guard_config_clamps_and_defaults(self):
        cfg = safety_guard.get_guard_config({
            "safety_daily_dm_cap": "999",      # 硬封顶 30
            "safety_hourly_dm_cap": "999",     # 不超过单日上限
            "safety_min_dm_interval_sec": "bad",
            "safety_assist_only": "0",
        })
        self.assertEqual(cfg["daily_dm_cap"], safety_guard.HARD_MAX_DAILY_DM_CAP)
        self.assertLessEqual(cfg["hourly_dm_cap"], cfg["daily_dm_cap"])
        self.assertEqual(cfg["min_dm_interval_sec"], 60)
        self.assertFalse(cfg["assist_only"])

    def test_is_assist_only_single_key(self):
        self.assertTrue(safety_guard.is_assist_only())  # 未配置默认开启
        self._seed_settings({"safety_assist_only": "0"})
        self.assertFalse(safety_guard.is_assist_only())

    def test_summary_counts(self):
        now = datetime.now(timezone.utc)
        self._seed_settings({"safety_daily_dm_cap": "10", "safety_daily_scrape_cap": "30"})
        with Session(self.engine) as s:
            s.add(DMLog(sec_uid="a", status="成功", sent_at=now))
            s.add(DMLog(sec_uid="b", status="失败", sent_at=now))
            s.add(DMLog(sec_uid="c", status="成功", sent_at=now - timedelta(days=2)))
            s.add(BroadcastLog(target_uid="d", status="成功", sent_at=now))
            s.add(Video(aweme_id="1", collected_at=now))
            s.add(Video(aweme_id="2", collected_at=now - timedelta(days=2)))
            s.commit()
        summary = safety_guard.get_safety_summary()
        self.assertEqual(summary["daily_dm_used"], 2)
        self.assertEqual(summary["hourly_dm_used"], 2)
        self.assertEqual(summary["daily_dm_cap"], 10)
        self.assertEqual(summary["daily_scrape_used"], 1)
        self.assertFalse(summary["cooldown"]["active"])

    def test_dm_used_pair_across_midnight(self):
        # 凌晨场景：近 1 小时窗口跨到昨日，昨日末尾的发送应计入小时数但不计入今日数
        today = datetime.now(timezone.utc).replace(hour=0, minute=10, second=0, microsecond=0)
        hour_ago = today - timedelta(minutes=50)
        with Session(self.engine) as s:
            s.add(DMLog(sec_uid="a", status="成功", sent_at=today - timedelta(minutes=20)))
            s.add(DMLog(sec_uid="b", status="成功", sent_at=today + timedelta(minutes=5)))
            s.commit()
            day, hour = safety_guard._dm_used_pair(s, today, hour_ago)
        self.assertEqual((day, hour), (1, 2))

    def test_check_dm_quotas_blocks_at_cap(self):
        now = datetime.now(timezone.utc)
        self._seed_settings({"safety_daily_dm_cap": "1", "safety_hourly_dm_cap": "1"})
        with Session(self.engine) as s:
            s.add(DMLog(sec_uid="a", status="成功", sent_at=now))
            s.commit()
        ok, msg = safety_guard.check_dm_quotas()
        self.assertFalse(ok)
        self.assertIn("单日", msg)


if __name__ == "__main__":
    unittest.main()
