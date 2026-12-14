"""数据库引擎、会话、建表。"""
from sqlalchemy import event
from sqlmodel import SQLModel, Session, create_engine, select
from typing import Generator

from app.config import settings, DATA_DIR

engine = create_engine(
    settings.db_url,
    echo=False,
    # check_same_thread=False: 允许 to_thread 工作线程用连接；
    # timeout=30: SQLite busy_timeout，并发写(打分线程 + 日志写入)时等待而非立即抛 "database is locked"。
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _connection_record):
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=30000")
    finally:
        cursor.close()


def init_db() -> None:
    """建表 + 轻量迁移 + 建索引 + 写入默认分组/设置 + 历史日志裁剪。"""
    import app.models  # noqa: F401  确保模型已注册
    SQLModel.metadata.create_all(engine)
    _migrate()
    _seed_defaults()
    prune_old_logs()


def prune_old_logs(keep_days: int = 14, max_rows: int = 5000) -> dict:
    """裁剪过旧或超量的日志表（runlog / livemessagelog / fgmessagelog），防止 SQLite 无限膨胀。"""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import text

    cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat()
    deleted = {}
    with engine.begin() as conn:
        for tbl in ("runlog", "livemessagelog", "fgmessagelog"):
            r1 = conn.execute(
                text(f"DELETE FROM {tbl} WHERE created_at < :cutoff"),
                {"cutoff": cutoff},
            )
            r2 = conn.execute(
                text(
                    f"DELETE FROM {tbl} WHERE id NOT IN "
                    f"(SELECT id FROM {tbl} ORDER BY id DESC LIMIT :lim)"
                ),
                {"lim": max_rows},
            )
            deleted[tbl] = (r1.rowcount or 0) + (r2.rowcount or 0)
    return deleted


def _migrate() -> None:
    """create_all 不会给已存在的表加列，需手动 ALTER（幂等）。
    - lead.uid：私信直接用采集到的数字 uid，免再查风控的 www /profile/other。
    - comment.is_scored：标记已打分评论，避免非线索评论被反复送去 LLM 计费。"""
    from sqlalchemy import text

    with engine.begin() as conn:
        dm_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(dmlog)"))}
        if "target_uid" not in dm_cols:
            # 旧会话日志的 sec_uid 可能是会话号，不能据此推断接收人。
            conn.execute(text("ALTER TABLE dmlog ADD COLUMN target_uid TEXT NOT NULL DEFAULT ''"))
        lead_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(lead)"))}
        if "uid" not in lead_cols:
            conn.execute(text("ALTER TABLE lead ADD COLUMN uid TEXT DEFAULT ''"))
        # 回填：comment_id 关联的 comment.uid（仅填空的，可安全重复执行）
        conn.execute(text(
            "UPDATE lead SET uid = (SELECT c.uid FROM comment c WHERE c.id = lead.comment_id) "
            "WHERE (lead.uid IS NULL OR lead.uid = '') AND lead.comment_id IS NOT NULL"
        ))

        cmt_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(comment)"))}
        if "is_scored" not in cmt_cols:
            conn.execute(text("ALTER TABLE comment ADD COLUMN is_scored INTEGER DEFAULT 0"))
            # 首次迁移：把已生成线索的评论标记为已打分
            conn.execute(text(
                "UPDATE comment SET is_scored = 1 "
                "WHERE id IN (SELECT comment_id FROM lead WHERE comment_id IS NOT NULL)"
            ))

        # 幂等补齐高频查询复合索引
        for ddl in (
            "CREATE INDEX IF NOT EXISTS idx_video_status_collected ON video(status, collected_at)",
            "CREATE INDEX IF NOT EXISTS idx_lead_level_status_score ON lead(intent_level, status, intent_score)",
            "CREATE INDEX IF NOT EXISTS idx_lead_collected ON lead(collected_at)",
            "CREATE INDEX IF NOT EXISTS idx_dmlog_status_sent ON dmlog(status, sent_at)",
            "CREATE INDEX IF NOT EXISTS idx_bclog_plan_status_sent ON broadcastlog(plan_id, status, sent_at)",
            # 线索列表按状态/分组筛选后按分数排序；uid 去重/黑名单查询；护栏计数按状态+时间
            "CREATE INDEX IF NOT EXISTS idx_lead_status_score_collected ON lead(status, intent_score, collected_at)",
            "CREATE INDEX IF NOT EXISTS idx_lead_group_score ON lead(group_id, intent_score)",
            "CREATE INDEX IF NOT EXISTS idx_lead_uid ON lead(uid)",
            "CREATE INDEX IF NOT EXISTS idx_dmlog_lead_status ON dmlog(lead_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_bclog_status_sent ON broadcastlog(status, sent_at)",
            "CREATE INDEX IF NOT EXISTS idx_bclog_target_status ON broadcastlog(target_uid, status)",
            "CREATE INDEX IF NOT EXISTS idx_video_collected ON video(collected_at)",
        ):
            conn.execute(text(ddl))


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session


def _seed_defaults() -> None:
    """首次启动写入默认分组与系统设置。"""
    from app.models import Group, SystemSetting

    with Session(engine) as session:
        if not session.exec(select(Group)).first():
            session.add(Group(
                name="默认分组",
                keywords_a="多少钱|价格|太贵|便宜|收费|套餐|免费试用|求推荐|哪个好|想换",
                keywords_b="效果怎么样|好用吗|怎么样|求教程|想了解|怎么收费",
                competitor_authors="",
            ))
            session.commit()

        defaults = {
            "collect_keywords": "\n".join(settings.default_keywords),
            "competitor_authors": "\n".join(settings.default_competitor_authors),
            "dm_template": settings.default_dm_template,
            "intent_threshold_high": "70",
            "intent_threshold_mid": "45",
            "mine_first_count": "20",
            "mine_more_count": "30",
            "reply_level2": False,
            "dedup_comment": True,
            "dedup_lead": True,
            "concurrency": "5",
            "blacklist_authors": "",
            # 行业无关化：意图提示词/产品名/私信模式（{product} 调用时替换）
            "product_name": settings.default_product_name,
            "intent_prompt": settings.default_intent_prompt,
            "dm_mode": settings.default_dm_mode,
            "dm_gen_prompt": settings.default_dm_gen_prompt,
            # 合规与账号保护性护栏（默认最小风险配置）
            "safety_assist_only": "1",
            "safety_circuit_breaker": "1",
            "safety_active_hours_only": "1",
            "safety_active_hour_start": "8",
            "safety_active_hour_end": "22",
            "safety_daily_dm_cap": "10",
            "safety_hourly_dm_cap": "5",
            "safety_min_dm_interval_sec": "60",
            "safety_max_consecutive_fails": "2",
            "safety_daily_scrape_cap": "30",
            "safety_cooldown_minutes": "30",
            "safety_max_monitors": "1",
            "safety_max_monitor_minutes": "60",
            "safety_max_keywords_per_run": "3",
            "safety_max_links_per_run": "10",
            "safety_max_videos_per_keyword": "20",
            "safety_skip_missing_uid": "1",
            "safety_auto_reply_poll_sec": "60",
            "safety_max_convs_per_poll": "5",
            "safety_scrape_delay_min": "3",
            "safety_scrape_delay_max": "6",
        }
        for k, v in defaults.items():
            if not session.exec(select(SystemSetting).where(SystemSetting.key == k)).first():
                session.add(SystemSetting(key=k, value=str(v)))
        session.commit()

        # 首次启动自动初始化预置风控敏感词（避免空词库裸奔）
        from app.models import SensitiveWord
        if not session.exec(select(SensitiveWord)).first():
            from app.services.sensitive_words import DEFAULT_BLOCK_WORDS, invalidate_cache
            for w in DEFAULT_BLOCK_WORDS:
                session.add(SensitiveWord(word=w, level="拦截", replacement="***", enabled=True))
            session.commit()
            invalidate_cache()
