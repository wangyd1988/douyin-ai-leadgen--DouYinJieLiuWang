"""数据库引擎、会话、建表。"""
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


def init_db() -> None:
    """建表 + 轻量迁移 + 写入默认分组/设置。"""
    import app.models  # noqa: F401  确保模型已注册
    SQLModel.metadata.create_all(engine)
    _migrate()
    _seed_defaults()


def _migrate() -> None:
    """create_all 不会给已存在的表加列，需手动 ALTER（幂等）。
    - lead.uid：私信直接用采集到的数字 uid，免再查风控的 www /profile/other。"""
    from sqlalchemy import text

    with engine.begin() as conn:
        cols = {r[1] for r in conn.execute(text("PRAGMA table_info(lead)"))}
        if "uid" not in cols:
            conn.execute(text("ALTER TABLE lead ADD COLUMN uid TEXT DEFAULT ''"))
        # 回填：comment_id 关联的 comment.uid（仅填空的，可安全重复执行）
        conn.execute(text(
            "UPDATE lead SET uid = (SELECT c.uid FROM comment c WHERE c.id = lead.comment_id) "
            "WHERE (lead.uid IS NULL OR lead.uid = '') AND lead.comment_id IS NOT NULL"
        ))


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
            "mine_first_count": "30",
            "mine_more_count": "50",
            "reply_level2": True,
            "dedup_comment": True,
            "dedup_lead": True,
            "concurrency": "5",
            "blacklist_authors": "",
            # 行业无关化：意图提示词/产品名/私信模式（{product} 调用时替换）
            "product_name": settings.default_product_name,
            "intent_prompt": settings.default_intent_prompt,
            "dm_mode": settings.default_dm_mode,
            "dm_gen_prompt": settings.default_dm_gen_prompt,
        }
        for k, v in defaults.items():
            if not session.exec(select(SystemSetting).where(SystemSetting.key == k)).first():
                session.add(SystemSetting(key=k, value=str(v)))
        session.commit()
