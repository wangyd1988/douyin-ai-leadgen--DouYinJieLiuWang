"""敏感词管理：CRUD + 批量导入 + 文本校验。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.db import get_session
from app.models import SensitiveWord
from app.services import sensitive_words as sw_service

router = APIRouter(prefix="/api/sensitive-words", tags=["sensitive-words"])


class WordIn(BaseModel):
    word: str
    level: str = "拦截"        # 拦截/替换
    replacement: str = "***"
    enabled: bool = True


class BatchImportIn(BaseModel):
    words: list[str]
    level: str = "拦截"


class CheckTextIn(BaseModel):
    text: str


@router.get("")
def list_words(s: Session = Depends(get_session)):
    rows = s.exec(select(SensitiveWord).order_by(SensitiveWord.id.desc())).all()
    return {"total": len(rows), "items": [
        {"id": r.id, "word": r.word, "level": r.level,
         "replacement": r.replacement, "enabled": r.enabled,
         "hit_count": r.hit_count, "created_at": r.created_at}
        for r in rows
    ]}


@router.post("")
def add_word(payload: WordIn, s: Session = Depends(get_session)):
    word = payload.word.strip()
    if not word:
        raise HTTPException(400, "敏感词不能为空")
    exist = s.exec(select(SensitiveWord).where(SensitiveWord.word == word)).first()
    if exist:
        raise HTTPException(400, f"敏感词「{word}」已存在")
    row = SensitiveWord(word=word, level=payload.level,
                        replacement=payload.replacement, enabled=payload.enabled)
    s.add(row); s.commit()
    sw_service.invalidate_cache()
    return {"id": row.id, "ok": True}


@router.put("/{word_id}")
def update_word(word_id: int, payload: WordIn, s: Session = Depends(get_session)):
    row = s.get(SensitiveWord, word_id)
    if not row:
        raise HTTPException(404, "敏感词不存在")
    word = payload.word.strip()
    if not word:
        raise HTTPException(400, "敏感词不能为空")
    dup = s.exec(select(SensitiveWord).where(
        SensitiveWord.word == word, SensitiveWord.id != word_id
    )).first()
    if dup:
        raise HTTPException(400, f"敏感词「{word}」已存在")
    row.word = word
    row.level = payload.level
    row.replacement = payload.replacement
    row.enabled = payload.enabled
    s.add(row); s.commit()
    sw_service.invalidate_cache()
    return {"ok": True}


@router.delete("/{word_id}")
def delete_word(word_id: int, s: Session = Depends(get_session)):
    row = s.get(SensitiveWord, word_id)
    if not row:
        raise HTTPException(404, "敏感词不存在")
    s.delete(row); s.commit()
    sw_service.invalidate_cache()
    return {"ok": True}


@router.post("/batch-import")
def batch_import(payload: BatchImportIn, s: Session = Depends(get_session)):
    result = sw_service.batch_import([w.strip() for w in payload.words if w.strip()], payload.level)
    return result


@router.post("/check")
def check_text(payload: CheckTextIn):
    safe, hits = sw_service.check_text(payload.text)
    filtered = sw_service.filter_text(payload.text)
    return {"safe": safe, "hits": hits, "filtered": filtered}


@router.post("/init-defaults")
def init_defaults(s: Session = Depends(get_session)):
    """初始化预置敏感词（仅当词库为空时）。"""
    count = len(s.exec(select(SensitiveWord)).all())
    if count > 0:
        return {"ok": True, "message": f"词库已有 {count} 条，跳过初始化"}
    result = sw_service.batch_import(sw_service.DEFAULT_BLOCK_WORDS, "拦截")
    return {"ok": True, "added": result["added"]}
