"""AI 意向识别：DeepSeek 打分（核心）+ 关键词兜底。

把 Comment 转成 Lead（高/中意向入库）。
"""
import json
import re
from pathlib import Path
from datetime import datetime
from typing import Optional

from sqlmodel import Session, select

from app.config import settings, has_deepseek, BASE_DIR
from app.db import engine
from app.models import Comment, Lead, Video, Group, SystemSetting
from app.schemas import log

_PROMPT_FILE = BASE_DIR / "app" / "prompts" / "intent.md"


def load_prompt() -> str:
    """意图识别提示词：优先用系统设置 intent_prompt，空则用默认；
    再把 {product} 替换为系统设置的 product_name（行业无关）。"""
    text, product = "", ""
    with Session(engine) as s:
        text = _get_setting(s, "intent_prompt", "")
        product = _get_setting(s, "product_name", "")
    if not text:
        text = settings.default_intent_prompt
    if product:
        text = text.replace("{product}", product)
    return text


# ---------------- DeepSeek 调用 ----------------
def _call_deepseek(comments: list[dict]) -> Optional[dict]:
    """批量调用 DeepSeek，返回 {"results":[...]} 或 None。comments: [{id,text}]"""
    from app.services import llm
    user_input = json.dumps(comments, ensure_ascii=False)
    messages = [
        {"role": "system", "content": load_prompt()},
        {"role": "user", "content": f"请对以下评论逐条判断是否为目标客户，"
                                    f"严格按指定JSON格式输出。评论列表：\n{user_input}"},
    ]
    content = llm.chat(messages, json_mode=True, max_tokens=2400)
    if not content:
        return None
    parsed = llm.parse_json_object(content)
    if parsed is None:
        log("【AI】LLM 返回非JSON，降级关键词打分", "warn")
    return parsed


# ---------------- 关键词兜底打分（行业无关的通用意向信号）----------------
# 身份/竞品信号强相关于具体行业，这里只保留通用询价/迁移/负向；行业专属词由 AI 模式或
# 使用者在「系统设置」补充关键词覆盖。AI 模式（DeepSeek）下此兜底通常不触发。
_IDENTITY = ["从业者", "商家", "工作室", "接单", "自营", "老板", "做这行"]
_PRICE = ["多少钱", "价格", "贵", "便宜", "收费", "套餐", "免费", "预算", "试用", "报价"]
_COMPETITOR = []   # 竞品名行业强相关，留空；按需在系统设置补充
_MIGRATE = ["太卡", "难用", "难学", "想换", "替代", "哪个好", "怎么样", "推荐"]
_NEG = ["互粉", "互赞", "求关注", "求回关", "加微信", "第一", "哈哈哈"]


def keyword_score(text: str) -> dict:
    """基于关键词的兜底打分。"""
    t = text.lower()
    if len(t.strip()) <= 2 or any(n in text for n in _NEG):
        return {"is_target": False, "intent_score": 8, "intent_level": "否",
                "signals": ["负向/无效"], "reason": "无效或营销评论"}
    score = 0
    signals = []
    if any(k in text for k in _PRICE):
        score += 35; signals.append("询价")
    if any(k in text for k in _MIGRATE):
        score += 25; signals.append("咨询/迁移")
    if any(k in text for k in _COMPETITOR):
        score += 15; signals.append("提及设计软件")
    if any(k in text for k in _IDENTITY):
        score += 20; signals.append("从业者身份")
    score = min(score + 10, 100)
    if score >= 70:
        level = "高"
    elif score >= 45:
        level = "中"
    elif score >= 20:
        level = "低"
    else:
        level = "否"
    return {"is_target": level in ("高", "中"), "intent_score": score,
            "intent_level": level, "signals": signals or ["弱相关"],
            "reason": "关键词匹配(兜底)"}


# ---------------- 统一入口 ----------------
def _thresholds() -> tuple[int, int]:
    with Session(engine) as s:
        hi = _get_setting(s, "intent_threshold_high", "70")
        mid = _get_setting(s, "intent_threshold_mid", "45")
    return int(hi), int(mid)


def _get_setting(s: Session, key: str, default: str) -> str:
    row = s.exec(select(SystemSetting).where(SystemSetting.key == key)).first()
    return row.value if row else default


def score_comments(comments: list[Comment], use_ai: Optional[bool] = None) -> list[dict]:
    """对一批评论打分。use_ai=True 强制AI，False 强制关键词，None=有key用AI。返回结果列表。"""
    if not comments:
        return []
    items = [{"id": str(c.id), "text": c.text} for c in comments]
    use_ai = has_deepseek() if use_ai is None else use_ai
    results_map: dict[str, dict] = {}

    if use_ai:
        log(f"【AI】DeepSeek 打分 {len(items)} 条评论", "info")
        # 分批，每批 20 条
        for i in range(0, len(items), 20):
            batch = items[i:i + 20]
            data = _call_deepseek(batch)
            if data and isinstance(data.get("results"), list):
                for r in data["results"]:
                    results_map[str(r.get("id"))] = r
            else:
                # 该批降级
                for it in batch:
                    results_map[it["id"]] = keyword_score(it["text"])
    else:
        log(f"【AI】未配置 DeepSeek，使用关键词打分 {len(items)} 条", "warn")
        for it in items:
            results_map[it["id"]] = keyword_score(it["text"])

    # 组装结果（附 score_by）
    out = []
    for c in comments:
        r = results_map.get(str(c.id)) or keyword_score(c.text)
        r["scored_by"] = "ai" if (use_ai and has_deepseek()) else "keyword"
        out.append((c, r))
    return out


def comments_to_leads(scored: list, group_id: Optional[int] = None) -> int:
    """把打分结果写入 Lead（按阈值校准等级，去重 sec_uid）。返回新增线索数。"""
    hi, mid = _thresholds()
    cnt = 0
    new_high_leads: list[dict] = []
    with Session(engine) as s:
        dedup_lead = _get_setting(s, "dedup_lead", "1").lower() in ("1", "true", "yes")
        existing_secuids = set()
        if dedup_lead:
            for sec_uid in s.exec(select(Lead.sec_uid)).all():
                if sec_uid:
                    existing_secuids.add(sec_uid)

        for c, r in scored:
            score = int(r.get("intent_score", 0))
            level = r.get("intent_level", "否")
            # 按系统设置阈值校准高/中意向等级
            if score >= hi:
                level = "高"
            elif score >= mid and level != "否":
                level = "中"
            if level == "否" or score < 20:
                continue
            # 去重：同 sec_uid 已有线索则跳过
            if dedup_lead and c.sec_uid and c.sec_uid in existing_secuids:
                continue
            video = s.get(Video, c.video_id) if c.video_id else None
            lead = Lead(
                comment_id=c.id,
                video_id=c.video_id,
                group_id=group_id or (video.group_id if video else None),
                sec_uid=c.sec_uid,
                uid=c.uid,
                nickname=c.nickname,
                douyin_id=c.douyin_id,
                comment_text=c.text,
                source_video_title=video.title if video else "",
                source_author=video.author_nickname if video else "",
                ip_region=c.ip_region,
                intent_score=score,
                intent_level=level,
                ai_signals=json.dumps(r.get("signals", []), ensure_ascii=False),
                ai_reason=r.get("reason", ""),
                scored_by=r.get("scored_by", "keyword"),
                status="待处理",
            )
            s.add(lead)
            if c.sec_uid:
                existing_secuids.add(c.sec_uid)
            cnt += 1
            if level == "高":
                new_high_leads.append({
                    "nickname": c.nickname,
                    "comment_text": c.text,
                    "intent_level": level,
                    "intent_score": score,
                    "source": video.title if video else "",
                })
        s.commit()

    # 高意向线索触发 webhook 通知（如配置了钉钉/飞书/企微）
    if new_high_leads:
        try:
            from app.services import notify
            for info in new_high_leads[:5]:  # 单批最多推 5 条防刷屏
                notify.notify_new_lead(info)
        except Exception:
            pass
    return cnt


def score_pending(comment_ids: Optional[list[int]] = None, use_ai: Optional[bool] = None) -> dict:
    """对未打分的评论打分并入库线索，并标记 is_scored=True 避免重复消耗 LLM。"""
    with Session(engine) as s:
        stmt = select(Comment)
        if comment_ids:
            stmt = stmt.where(Comment.id.in_(comment_ids))
        else:
            stmt = stmt.where(Comment.is_scored == False)  # noqa: E712
        comments = s.exec(stmt).all()
    if not comments:
        log("【AI】没有待打分的评论", "info")
        return {"scored": 0, "new_leads": 0, "high": 0, "mid": 0}
    scored = score_comments(comments, use_ai=use_ai)
    # 标记已打分（含被判为「否」的评论，避免下次重复送 LLM）
    scored_ids = [c.id for c in comments if c.id is not None]
    if scored_ids:
        with Session(engine) as s:
            for row in s.exec(select(Comment).where(Comment.id.in_(scored_ids))).all():
                row.is_scored = True
                s.add(row)
            s.commit()
    new_leads = comments_to_leads(scored)
    hi = sum(1 for _, r in scored if r.get("intent_level") == "高")
    mid = sum(1 for _, r in scored if r.get("intent_level") == "中")
    log(f"【AI】打分完成：{len(scored)} 条评论，高意向 {hi}、中意向 {mid}，新增线索 {new_leads}", "info")
    return {"scored": len(scored), "new_leads": new_leads, "high": hi, "mid": mid}
