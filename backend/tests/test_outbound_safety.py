import helpers  # noqa: F401  先隔离数据库，再加载应用

import asyncio
import sys
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, select

import app.services
from app.db import _migrate, _seed_defaults
from app.models import BroadcastLog, BroadcastPlan, Conversation, DMLog, Lead, SystemSetting
from app.routers import broadcast, leads, settings
from app.schemas import SettingsIn
from app.services import auto_reply, broadcast_engine, dm_sender, message_service, safety_guard as guard


class OutboundSafetyTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = helpers.reset_db()
        guard.reset_runtime_guards()
        with Session(self.engine) as s:
            s.add(SystemSetting(key="safety_active_hours_only", value="0"))
            s.add(Lead(id=1, uid="101", sec_uid="sec1"))
            s.add(Conversation(account_id=1, conversation_id="chat", participant_uid="101"))
            s.commit()

        def mock(patcher):
            self.addCleanup(patcher.stop)
            return patcher.start()

        for name in ("dm_api", "proxy_pool", "notify"):
            stub = Mock()
            mock(patch.dict(sys.modules, {f"app.services.{name}": stub}))
            mock(patch.object(app.services, name, stub, create=True))
        mock(patch.object(message_service, "_get_active_account",
                          return_value={"account_id": 1, "uid": "999", "cookies": {}}))
        self.post = mock(patch.object(message_service.requests, "post"))
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = {"status_code": 0}
        self.send = mock(patch.object(dm_sender, "_send_one", return_value=(True, "OK")))
        self.broadcast = mock(patch.object(broadcast_engine, "_send_target", return_value=(True, "OK")))

    def allow_mock_batch(self):
        with Session(self.engine) as s:
            s.add(SystemSetting(key="safety_assist_only", value="0"))
            s.commit()

    async def run_plan(self):
        with Session(self.engine) as s:
            s.add(BroadcastPlan(id=1, message_template="test"))
            s.commit()
        self.assertTrue((await broadcast_engine.start_plan(1))["ok"])
        await broadcast_engine._running_tasks[1]
        self.assertIsNone(guard.get_outbound_owner())

    async def test_seeded_defaults_block_all_automatic_dispatch(self):
        _seed_defaults()
        self.assertTrue((await dm_sender.send_dm([1], confirm=True))["assist_only"])
        self.assertTrue((await broadcast_engine.start_plan(1))["assist_only"])
        self.assertFalse(message_service.send_message("chat", "test", auto_sender_uid="101")["ok"])
        self.send.assert_not_awaited()
        self.broadcast.assert_not_awaited()
        self.post.assert_not_called()

    async def test_unconfirmed_target_remains_blocked_with_legacy_setting(self):
        self.allow_mock_batch()
        with Session(self.engine) as s:
            s.add(SystemSetting(key="safety_skip_missing_uid", value="0"))
            s.add(Lead(id=2, uid="", sec_uid="sec2"))
            s.commit()
        self.assertEqual((await dm_sender.send_dm([2], confirm=True))["skipped"], 1)
        self.send.assert_not_awaited()

    def test_legacy_logs_migrate_without_guessing_participant(self):
        with self.engine.begin() as conn:
            conn.execute(text("ALTER TABLE dmlog DROP COLUMN target_uid"))
            conn.execute(text("""
                INSERT INTO dmlog (sec_uid,nickname,message,status,error,dry_run,sent_at)
                VALUES ('chat','','','成功','',0,CURRENT_TIMESTAMP)
            """))
        _migrate()
        _migrate()
        with Session(self.engine) as s:
            self.assertEqual(s.exec(select(DMLog)).one().target_uid, "")
        self.assertEqual(guard.hourly_dm_used(), 1)

    def test_cooldown_cannot_be_cleared_by_ordinary_settings_or_partial_write(self):
        guard.trip_circuit_breaker("test", "blocked")
        before = guard.get_cooldown_status()
        self.assertEqual(before["reason"], "test: blocked")
        with Session(self.engine) as s, self.assertRaises(HTTPException):
            settings.put_settings(SettingsIn(settings={"safety_cooldown_until": "0"}), s)
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TRIGGER ignore_clear BEFORE UPDATE ON systemsetting
                WHEN NEW.key = 'safety_cooldown_reason'
                BEGIN SELECT RAISE(IGNORE); END
            """))
        try:
            with self.assertRaises(guard.SafetyStateError):
                guard.clear_cooldown()
            with Session(self.engine) as s:
                self.assertNotEqual(s.get(SystemSetting, "safety_cooldown_until").value, "0")
                self.assertEqual(s.get(SystemSetting, "safety_cooldown_reason").value, before["reason"])
        finally:
            with self.engine.begin() as conn:
                conn.execute(text("DROP TRIGGER ignore_clear"))
            guard.clear_cooldown()

    def test_stale_release_cannot_unlock_new_task_with_same_name(self):
        first, _ = guard.try_acquire_outbound("dm_sender")
        guard.release_outbound(first)
        second, _ = guard.try_acquire_outbound("dm_sender")
        guard.release_outbound(first)
        self.assertEqual(guard.get_outbound_owner(), "dm_sender")
        guard.release_outbound(second)
        self.assertIsNone(guard.get_outbound_owner())

    def test_unreadable_settings_never_mean_no_cooldown(self):
        with self.engine.begin() as conn:
            conn.execute(text("DROP TABLE systemsetting"))
        with self.assertRaisesRegex(RuntimeError, "读取"):
            guard.get_cooldown_status()
        with self.assertRaisesRegex(RuntimeError, "读取"):
            guard.check_dm_interval()
        self.post.assert_not_called()

    def test_cooldown_write_failure_rolls_back_and_stays_stopped(self):
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TRIGGER deny_reason BEFORE INSERT ON systemsetting
                WHEN NEW.key = 'safety_cooldown_reason'
                BEGIN SELECT RAISE(ABORT, 'injected'); END
            """))
        try:
            with self.assertRaisesRegex(RuntimeError, "熔断"):
                guard.trip_circuit_breaker("test", "blocked")
            with Session(self.engine) as s:
                self.assertIsNone(s.get(SystemSetting, "safety_cooldown_until"))
            self.assertTrue(guard.get_cooldown_status()["active"])
            self.assertFalse(message_service.send_message("chat", "test")["ok"])
            self.post.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "熔断"):
                settings.clear_safety_cooldown()
            self.assertTrue(guard.get_cooldown_status()["active"])
        finally:
            with self.engine.begin() as conn:
                conn.execute(text("DROP TRIGGER deny_reason"))
            guard.clear_cooldown()
        self.assertFalse(guard.get_cooldown_status()["active"])

    async def test_block_during_batch_survives_writeback_and_skips_next(self):
        self.allow_mock_batch()
        with Session(self.engine) as s:
            s.add(Lead(id=2, uid="102", sec_uid="sec2"))
            s.commit()

        async def block_both(*args):
            with Session(self.engine) as s:
                leads.block(1, s)
                leads.block(2, s)
            return True, "OK"

        self.send.side_effect = block_both
        with patch.object(asyncio, "sleep"):
            await dm_sender.send_dm([1, 2], confirm=True)
        self.send.assert_awaited_once()
        with Session(self.engine) as s:
            self.assertEqual([s.get(Lead, i).status for i in (1, 2)], ["黑名单", "黑名单"])

    async def test_block_during_broadcast_survives_success(self):
        self.allow_mock_batch()

        async def block(*args):
            with Session(self.engine) as s:
                leads.block(1, s)
            return True, "OK"

        self.broadcast.side_effect = block
        await self.run_plan()
        self.broadcast.assert_awaited_once()
        with Session(self.engine) as s:
            self.assertEqual(s.get(Lead, 1).status, "黑名单")

    def test_chat_requires_known_unblocked_participant_for_current_account(self):
        with Session(self.engine) as s:
            leads.block(1, s)
            s.add(Conversation(account_id=1, conversation_id="empty"))
            s.add(Conversation(account_id=2, conversation_id="other", participant_uid="102"))
            s.add(Conversation(account_id=1, conversation_id="alias", participant_sec_uid="sec1"))
            s.commit()
        for cid in ("chat", "alias", "empty", "other", "missing"):
            with self.subTest(conversation=cid):
                self.assertFalse(message_service.send_message(cid, "test")["ok"])
        self.post.assert_not_called()

    async def test_delete_plan_preserves_history_and_quota_without_reusing_plan_id(self):
        self.allow_mock_batch()
        await self.run_plan()
        with Session(self.engine) as s:
            broadcast.delete_plan(1, s)
            self.assertIsNone(s.get(BroadcastPlan, 1))
            self.assertEqual(len(s.exec(select(BroadcastLog)).all()), 1)
            self.assertEqual(broadcast.plan_logs(1, s)["total"], 0)
        self.assertTrue(guard.already_contacted(uid="101"))
        self.assertEqual((guard.daily_dm_used(), guard.hourly_dm_used()), (1, 1))

    def test_chat_success_identifies_participant_not_conversation(self):
        self.assertTrue(message_service.send_message("chat", "test")["ok"])
        self.assertTrue(guard.already_contacted(uid="101"))
        self.assertTrue(guard.already_contacted(sec_uid="sec1"))
        self.assertFalse(guard.already_contacted(sec_uid="chat"))
        self.assertEqual(guard.daily_dm_used(), 1)
        guard.reset_runtime_guards()
        self.assertFalse(guard.check_dm_interval()[0])

    def test_ambiguous_chat_response_stops_even_after_cooldown_clear(self):
        self.post.return_value.json.return_value = {"status_code": False}
        result = message_service.send_message("chat", "test")
        self.assertTrue(result["review_required"])
        self.assertFalse(result["ok"])
        guard.clear_cooldown()
        self.assertTrue(guard.get_safety_summary()["outbound_review_required"])
        self.assertFalse(message_service.send_message("chat", "test")["ok"])
        self.post.assert_called_once()

    def test_missing_result_with_risk_signal_keeps_both_stops(self):
        self.post.return_value.json.return_value = {"status_msg": "blocked"}
        result = message_service.send_message("chat", "test")
        self.assertTrue(result["review_required"])
        summary = guard.get_safety_summary()
        self.assertTrue(summary["cooldown"]["active"])
        self.assertTrue(summary["outbound_review_required"])

    def test_unconfirmed_insert_never_dispatches(self):
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TRIGGER ignore_log BEFORE INSERT ON dmlog
                BEGIN SELECT RAISE(IGNORE); END
            """))
        result = message_service.send_message("chat", "test")
        self.assertFalse(result["ok"])
        self.post.assert_not_called()

    def test_sqlite_write_contention_refuses_without_later_dispatch(self):
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            result = message_service.send_message("chat", "test")
        self.assertFalse(result["ok"])
        self.post.assert_not_called()
        self.assertIsNone(guard.get_outbound_owner())

    async def test_broadcast_rollback_cannot_count_or_retry_success(self):
        self.allow_mock_batch()
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TRIGGER deny_count BEFORE UPDATE OF total_success ON broadcastplan
                BEGIN SELECT RAISE(ABORT, 'injected'); END
            """))
        await self.run_plan()
        with Session(self.engine) as s:
            plan = s.get(BroadcastPlan, 1)
            self.assertEqual((plan.status, plan.total_success), ("已暂停", 0))
            self.assertEqual(s.get(Lead, 1).status, "待处理")
            self.assertEqual(s.exec(select(BroadcastLog)).one().status, "待人工核实")
        self.assertFalse((await broadcast_engine.start_plan(1))["ok"])
        self.broadcast.assert_awaited_once()

    def test_duplicate_chat_and_stale_automatic_participant_are_blocked(self):
        self.allow_mock_batch()
        with Session(self.engine) as s:
            s.add(SystemSetting(key="safety_min_dm_interval_sec", value="0"))
            s.commit()
        self.assertFalse(message_service.send_message("chat", "test", auto_sender_uid="102")["ok"])
        self.assertTrue(message_service.send_message("chat", "test")["ok"])
        self.assertFalse(message_service.send_message("chat", "test")["ok"])
        self.post.assert_called_once()

    def test_ignore_cannot_overwrite_blacklist(self):
        with Session(self.engine) as s:
            leads.block(1, s)
            with self.assertRaises(HTTPException):
                leads.ignore(1, s)
        self.assertTrue(guard.is_blacklisted_target(uid="101"))

    async def test_cancelled_batch_cannot_be_retried(self):
        self.allow_mock_batch()
        self.send.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await dm_sender.send_dm([1], confirm=True)
        self.assertIsNone(guard.get_outbound_owner())
        guard.reset_runtime_guards()
        await dm_sender.send_dm([1], confirm=True)
        self.send.assert_awaited_once()
        self.assertTrue(guard.get_safety_summary()["outbound_review_required"])

    def test_chat_log_insert_failure_prevents_dispatch(self):
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TRIGGER deny_log BEFORE INSERT ON dmlog
                BEGIN SELECT RAISE(ABORT, 'injected'); END
            """))
        result = message_service.send_message("chat", "test")
        self.assertFalse(result["ok"])
        self.assertIn("记录", result["error"])
        self.post.assert_not_called()

    def test_chat_final_write_failure_keeps_durable_hold_after_restart(self):
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TRIGGER deny_success BEFORE UPDATE ON dmlog
                WHEN NEW.status = '成功'
                BEGIN SELECT RAISE(ABORT, 'injected'); END
            """))
        result = message_service.send_message("chat", "test")
        self.assertFalse(result["ok"])
        self.assertTrue(result["review_required"])
        guard.reset_runtime_guards()
        self.assertFalse(message_service.send_message("chat", "test")["ok"])
        self.post.assert_called_once()
        with Session(self.engine) as s:
            self.assertEqual(s.exec(select(DMLog)).one().status, "待人工核实")
        self.assertTrue(guard.already_contacted(uid="101"))
        self.assertEqual((guard.daily_dm_used(), guard.hourly_dm_used()), (1, 1))

    async def test_uncertain_dm_stops_batch_and_blocks_other_channels(self):
        self.allow_mock_batch()
        with Session(self.engine) as s:
            s.add(Lead(id=2, uid="102", sec_uid="sec2"))
            s.add(BroadcastPlan(id=1))
            s.commit()
        self.send.side_effect = TimeoutError("injected")
        with patch.object(asyncio, "sleep"):
            result = await dm_sender.send_dm([1, 2], confirm=True)
        self.send.assert_awaited_once()
        self.assertEqual(result["success"], 0)
        self.assertIn("待人工核实", result["reason"])
        guard.reset_runtime_guards()
        self.assertFalse((await broadcast_engine.start_plan(1))["ok"])
        self.assertFalse(message_service.send_message("chat", "test")["ok"])
        self.post.assert_not_called()
        self.assertTrue(guard.already_contacted(sec_uid="sec1"))

    async def test_uncertain_broadcast_pauses_and_survives_plan_deletion(self):
        self.allow_mock_batch()
        self.broadcast.return_value = (False, "发送请求异常: TimeoutError")
        await self.run_plan()
        with Session(self.engine) as s:
            plan = s.get(BroadcastPlan, 1)
            self.assertEqual((plan.status, plan.total_success), ("已暂停", 0))
            broadcast.delete_plan(1, s)
            self.assertEqual(s.exec(select(BroadcastLog)).one().status, "待人工核实")
        self.assertTrue(guard.already_contacted(uid="101"))
        self.assertFalse(guard.check_dm_quotas()[0])

    async def test_poll_does_not_send_to_unknown_mismatched_or_blocked_sender(self):
        self.allow_mock_batch()
        with Session(self.engine) as s:
            leads.block(1, s)
        convs = [{"conversation_id": "chat", "participant_uid": "101"}]
        messages = [{"sender_uid": uid, "server_msg_id": i} for i, uid in enumerate(("", "102", "101"))]

        async def end_poll(coro, **kwargs):
            coro.close()
            auto_reply.stop_message_polling()

        with patch.object(message_service, "fetch_conversations", return_value=convs), \
             patch.object(message_service, "fetch_messages", return_value=messages), \
             patch.object(auto_reply, "process_incoming_message", return_value={"reply_content": "test"}), \
             patch.object(asyncio, "wait_for", side_effect=end_poll):
            await auto_reply.start_message_polling()
        self.post.assert_not_called()

    async def test_overlapping_batches_and_chat_cannot_share_one_slot(self):
        self.allow_mock_batch()
        with Session(self.engine) as s:
            s.add(SystemSetting(key="safety_daily_dm_cap", value="1"))
            s.commit()

        entered, finish = asyncio.Event(), asyncio.Event()

        async def hold_first(*args):
            if not entered.is_set():
                entered.set()
                await finish.wait()
            return True, "OK"

        self.send.side_effect = hold_first
        first = asyncio.create_task(dm_sender.send_dm([1], confirm=True))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            duplicate = await dm_sender.send_dm([1], confirm=True)
            chat = message_service.send_message("chat", "test")
            self.assertTrue(duplicate.get("busy"), duplicate)
            self.assertTrue(chat.get("busy"), chat)
            self.assertIsNotNone(guard.get_outbound_owner())
        finally:
            finish.set()
            await first
        self.send.assert_awaited_once()
        self.post.assert_not_called()
        self.assertEqual(guard.daily_dm_used(), 1)
        self.assertIsNone(guard.get_outbound_owner())
