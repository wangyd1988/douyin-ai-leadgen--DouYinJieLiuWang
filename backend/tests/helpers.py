"""测试隔离引导：必须在 import app.* 之前导入本模块。

把 APP_DATA_DIR / DATABASE_URL 指向一次性临时目录，确保测试绝不触碰
backend/data/app.db 的真实数据。各测试模块第一行 `import helpers` 即可
（unittest discover -s tests 时 tests 目录在 sys.path 中）。
"""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

if "app.config" not in sys.modules:
    _tmp = Path(tempfile.mkdtemp(prefix="leadgen-tests-"))
    os.environ["APP_DATA_DIR"] = str(_tmp)
    os.environ["DATABASE_URL"] = f"sqlite:///{_tmp / 'test.db'}"
    TEST_DATA_DIR = _tmp
    with patch("dotenv.load_dotenv", return_value=False):
        import app.config
else:
    raise RuntimeError("必须先导入 tests.helpers，拒绝在未隔离的应用配置上运行测试")


def reset_db():
    """在临时库上重建全部表，返回 engine。"""
    import app.models  # noqa: F401  注册全部模型
    from sqlmodel import SQLModel

    from app.db import engine

    if Path(engine.url.database).resolve() != (TEST_DATA_DIR / "test.db").resolve():
        raise RuntimeError("拒绝重建临时测试库以外的数据库")
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    return engine
