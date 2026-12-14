"""敏感词过滤：拦截 / 替换，供 DM 发送、自动回复、广播共用。"""
import re
from functools import lru_cache
from typing import Optional

from sqlmodel import Session, select

from app.db import engine
from app.models import SensitiveWord

# 缓存版本号：增删改敏感词后 +1，触发 _load_cache 失效
_cache_version = 0


@lru_cache(maxsize=1)
def _load_cache(version: int):
    """加载启用的敏感词，返回 (block_words, replace_map)。"""
    block_words: list[str] = []
    replace_map: dict[str, str] = {}
    with Session(engine) as s:
        rows = s.exec(select(SensitiveWord).where(SensitiveWord.enabled == True)).all()  # noqa: E712
        for r in rows:
            if r.level == "拦截":
                block_words.append(r.word)
            else:
                replace_map[r.word] = r.replacement or "***"
    return block_words, replace_map


def _get_cache():
    global _cache_version
    return _load_cache(_cache_version)


def invalidate_cache():
    """增删改敏感词后调用，使缓存失效。"""
    global _cache_version
    _cache_version += 1


def _bump_hits(words: list[str]) -> None:
    if not words:
        return
    try:
        with Session(engine) as s:
            rows = s.exec(select(SensitiveWord).where(SensitiveWord.word.in_(words))).all()
            for r in rows:
                r.hit_count = (r.hit_count or 0) + 1
                s.add(r)
            s.commit()
    except Exception:
        pass


def check_text(text: str, record_hit: bool = False) -> tuple[bool, list[str]]:
    """检查文本是否命中拦截级敏感词。返回 (是否安全, 命中的词列表)。"""
    if not text:
        return True, []
    block_words, _ = _get_cache()
    hits = [w for w in block_words if w in text]
    if hits and record_hit:
        _bump_hits(hits)
    return len(hits) == 0, hits


def filter_text(text: str, record_hit: bool = False) -> str:
    """过滤文本：替换级敏感词替换为掩码。"""
    if not text:
        return text
    _, replace_map = _get_cache()
    matched = []
    for word, rep in replace_map.items():
        if word in text:
            text = text.replace(word, rep)
            matched.append(word)
    if matched and record_hit:
        _bump_hits(matched)
    return text


def sanitize_message(text: str, record_hit: bool = True) -> tuple[str, Optional[str]]:
    """消息发送前的完整处理。返回 (处理后的文本, 拦截原因或 None)。
    - 拦截级命中：返回原始文本 + 拦截原因（调用方决定是否阻止发送）
    - 替换级命中：替换后返回
    """
    safe, hits = check_text(text, record_hit=record_hit)
    if not safe:
        return text, f"命中拦截词: {', '.join(hits[:5])}"
    filtered = filter_text(text, record_hit=record_hit)
    if filtered != text:
        return filtered, None
    return text, None


def batch_import(words: list[str], level: str = "拦截") -> dict:
    """批量导入敏感词（已存在的跳过）。"""
    added = 0
    with Session(engine) as s:
        existing = set(w.word for w in s.exec(select(SensitiveWord)).all())
        for w in words:
            w = w.strip()
            if w and w not in existing:
                s.add(SensitiveWord(word=w, level=level))
                existing.add(w)
                added += 1
        s.commit()
    if added:
        invalidate_cache()
    return {"added": added, "duplicated": len(words) - added}


def export_words() -> list[dict]:
    """导出全部敏感词（供前端复制/备份）。"""
    with Session(engine) as s:
        rows = s.exec(select(SensitiveWord)).all()
        return [{"word": r.word, "level": r.level, "enabled": r.enabled} for r in rows]


# 预置高频风控词（首次初始化用）
DEFAULT_BLOCK_WORDS = [
    "加微信", "加V", "加v", "私我", "私聊我", "低价出售", "刷单",
    "兼职", "日入过千", "稳赚不赔", "零风险", "点击链接", "免费领取",
]
