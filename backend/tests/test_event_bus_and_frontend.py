import helpers  # noqa: F401  必须先于 app.* 导入，隔离临时数据库

import asyncio
import re
import unittest
from pathlib import Path

from app.schemas import EventBus

REPO = Path(__file__).resolve().parents[2]


class EventBusTest(unittest.TestCase):
    def test_full_queue_drops_oldest_keeps_newest(self):
        q = asyncio.Queue(maxsize=3)
        for msg in ("a", "b", "c"):
            EventBus._safe_put(q, msg)
        EventBus._safe_put(q, "d")  # 满时应丢 a、保留 d，而非丢新消息
        self.assertEqual([q.get_nowait() for _ in range(3)], ["b", "c", "d"])

    def test_subscribe_unsubscribe(self):
        bus = EventBus()
        q = bus.subscribe()
        self.assertEqual(len(bus._subscribers), 1)
        bus.unsubscribe(q)
        self.assertEqual(len(bus._subscribers), 0)


class FrontendIconsTest(unittest.TestCase):
    """main.js 按需注册图标后，所有字符串图标（菜单/统计卡）都必须在注册表内。"""

    def test_string_icons_all_registered_and_no_wildcard_import(self):
        main_js = (REPO / "frontend/src/main.js").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"^import \* as", main_js, re.M))

        string_icons = set()
        for rel in ("frontend/src/layout/MainLayout.vue", "frontend/src/views/Dashboard.vue"):
            text = (REPO / rel).read_text(encoding="utf-8")
            string_icons.update(re.findall(r"icon:\s*'([A-Z][A-Za-z]+)'", text))
        self.assertGreaterEqual(len(string_icons), 15)

        # 注册表：main.js 中具名导入的图标名
        m = re.search(r"import\s*\{([^}]+)\}\s*from\s*'@element-plus/icons-vue'", main_js)
        self.assertIsNotNone(m, "main.js 应具名导入图标")
        registered = {name.strip() for name in m.group(1).split(",") if name.strip()}
        self.assertEqual(string_icons - registered, set())


class TestIsolationTest(unittest.TestCase):
    def test_data_dir_is_temp_not_real_data(self):
        from app.config import BASE_DIR, DATA_DIR

        self.assertNotEqual(DATA_DIR.resolve(), (BASE_DIR / "data").resolve())


if __name__ == "__main__":
    unittest.main()
