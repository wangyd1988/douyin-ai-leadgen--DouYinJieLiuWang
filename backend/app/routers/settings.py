"""系统设置 + AI 测试。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from app.db import get_session
from app.models import SystemSetting
from app.schemas import SettingsIn, AIModelsIn
from app.config import settings as cfg, has_deepseek
from app.services import intent_ai, safety_guard

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/settings")
def get_settings(s: Session = Depends(get_session)):
    rows = s.exec(select(SystemSetting)).all()
    data = {r.key: r.value for r in rows}
    # 绝不向前端下发明文 API Key
    data.pop("ai_api_key", None)
    # 类型转换
    for k in ("reply_level2", "dedup_comment", "dedup_lead",
              "safety_assist_only", "safety_circuit_breaker", "safety_active_hours_only",
              "safety_skip_missing_uid"):
        if k in data:
            data[k] = str(data[k]).lower() in ("1", "true", "yes")
    for k in safety_guard.COOLDOWN_KEYS:
        data.pop(k, None)
    summary = safety_guard.get_safety_summary()
    # AI 配置（DB 优先，回退 .env）；API Key 仅返回掩码
    from app.services import llm
    acfg = llm.ai_config()
    key = acfg["api_key"]
    masked = (key[:3] + "****" + key[-4:]) if len(key) > 8 else ("****" if key else "")
    return {**data,
            "safety_assist_only": summary["assist_only"],
            "safety_circuit_breaker": summary["circuit_breaker"],
            "safety_active_hours_only": summary["active_hours_only"],
            "safety_active_hour_start": summary["active_hour_start"],
            "safety_active_hour_end": summary["active_hour_end"],
            "safety_daily_dm_cap": summary["daily_dm_cap"],
            "safety_daily_dm_used": summary["daily_dm_used"],
            "safety_hourly_dm_cap": summary["hourly_dm_cap"],
            "safety_hourly_dm_used": summary["hourly_dm_used"],
            "safety_min_dm_interval_sec": summary["min_dm_interval_sec"],
            "safety_max_consecutive_fails": summary["max_consecutive_fails"],
            "safety_daily_scrape_cap": summary["daily_scrape_cap"],
            "safety_daily_scrape_used": summary["daily_scrape_used"],
            "safety_cooldown_minutes": summary["cooldown_minutes"],
            "safety_max_monitors": summary["max_monitors"],
            "safety_max_monitor_minutes": summary["max_monitor_minutes"],
            "safety_max_keywords_per_run": summary["max_keywords_per_run"],
            "safety_max_links_per_run": summary["max_links_per_run"],
            "safety_max_videos_per_keyword": summary["max_videos_per_keyword"],
            "safety_skip_missing_uid": summary["skip_missing_uid"],
            "safety_auto_reply_poll_sec": summary["auto_reply_poll_sec"],
            "safety_max_convs_per_poll": summary["max_convs_per_poll"],
            "safety_active_monitors": summary["active_monitors"],
            "safety_outbound_busy": summary["outbound_busy"],
            "safety_outbound_review_required": summary["outbound_review_required"],
            "safety_cooldown": summary["cooldown"],
            "safety_in_active_hours": summary["in_active_hours"],
            "safety_scrape_delay_min": summary["scrape_delay_min"],
            "safety_scrape_delay_max": summary["scrape_delay_max"],
            "ai_provider": acfg["provider"], "ai_base_url": acfg["base_url"],
            "ai_model": acfg["model"], "ai_has_key": bool(key), "ai_api_key_masked": masked,
            # 向后兼容旧前端字段
            "deepseek_configured": has_deepseek(),
            "deepseek_model": acfg["model"],
            "dm_max_per_run": cfg.dm_max_per_run,
            "dm_delay_min": cfg.dm_delay_min,
            "dm_delay_max": cfg.dm_delay_max}


@router.put("/settings")
def put_settings(payload: SettingsIn, s: Session = Depends(get_session)):
    if safety_guard.COOLDOWN_KEYS.intersection(payload.settings):
        raise HTTPException(400, "熔断状态不能通过通用设置修改")
    for k, v in payload.settings.items():
        # API Key：空值或掩码串保持原值（GET 返回掩码，避免回写覆盖真实 key）
        if k == "ai_api_key" and (not v or "****" in str(v)):
            continue
        row = s.exec(select(SystemSetting).where(SystemSetting.key == k)).first()
        val = "1" if v is True else ("0" if v is False else str(v))
        if row:
            row.value = val
        else:
            row = SystemSetting(key=k, value=val)
        s.add(row)
    s.commit()
    return {"ok": True}


@router.post("/ai/models")
def ai_models(payload: AIModelsIn):
    """拉取可用模型列表（设置页选厂商+填 key 后自动拉取模型）。"""
    from app.services import llm
    return llm.list_models(payload.provider, payload.api_key, payload.base_url)


@router.post("/ai/test")
def ai_test(s: Session = Depends(get_session)):
    """用一条样例评论测试 AI 打分链路。"""
    sample = "现在用的方案太卡了，想换个好用的，你们这个多少钱，能免费试用吗"
    from app.models import Comment
    c = Comment(id=0, cid="t", text=sample, nickname="测试", sec_uid="t",
                video_id=None)
    result = intent_ai.score_comments([c], use_ai=None)
    return {"sample": sample, "result": result[0][1] if result else None,
            "deepseek_configured": has_deepseek()}


@router.get("/ai/prompt-default")
def prompt_default():
    """返回提示词默认文本（供前端「恢复默认」，不落库）。"""
    return {"intent_prompt": cfg.default_intent_prompt,
            "dm_gen_prompt": cfg.default_dm_gen_prompt}


@router.get("/safety/status")
def safety_status():
    """查询安全护栏状态（含配额与熔断冷却状态）。"""
    return safety_guard.get_safety_summary()


@router.post("/safety/clear-cooldown")
def clear_safety_cooldown():
    """手动解除熔断冷却保护期。"""
    return safety_guard.clear_cooldown()
