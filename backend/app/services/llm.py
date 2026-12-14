"""通用 LLM 调用封装：意图打分、私信生成等共用。

配置来源：DB 系统设置（UI 可配）优先，回退到 .env（deepseek_*）。
支持任意 OpenAI 兼容厂商（DeepSeek / OpenAI / 智谱 / 通义 / Kimi / 自定义）。
"""
from typing import Optional

import httpx

from app.config import settings, AI_VENDORS
from app.schemas import log


def ai_config() -> dict:
    """读取生效的 AI 配置：DB（UI 配置）优先，回退 .env。"""
    from sqlmodel import Session, select
    provider, api_key, base_url, model = "deepseek", "", "", ""
    try:
        from app.db import engine
        from app.models import SystemSetting
        with Session(engine) as s:
            rows = {r.key: r.value for r in s.exec(select(SystemSetting)).all()}
        provider = rows.get("ai_provider", "") or "deepseek"
        api_key = rows.get("ai_api_key", "") or ""
        base_url = rows.get("ai_base_url", "") or ""
        model = rows.get("ai_model", "") or ""
    except Exception:
        pass
    # 回退到 .env
    if not api_key:
        api_key = settings.deepseek_api_key
    if not base_url:
        base_url = AI_VENDORS.get(provider, {}).get("base_url", "") or settings.deepseek_base_url
    if not model:
        model = settings.deepseek_model
    return {"provider": provider, "base_url": base_url, "api_key": api_key, "model": model}


def has_ai() -> bool:
    return bool(ai_config().get("api_key"))


def list_models(provider: Optional[str] = None, api_key: Optional[str] = None,
                base_url: Optional[str] = None) -> dict:
    """拉取可用模型列表。provider/api_key/base_url 任一为空则用已保存配置。
    返回 {"models": [...], "base_url": "...", "error": "..."}。"""
    cfg = ai_config()
    provider = provider or cfg["provider"]
    api_key = api_key or cfg["api_key"]
    base_url = base_url or cfg["base_url"] or AI_VENDORS.get(provider, {}).get("base_url", "")
    if not api_key or not base_url:
        return {"models": [], "error": "缺少 API Key 或 Base URL"}
    try:
        with httpx.Client(timeout=20) as client:
            r = client.get(f"{base_url.rstrip('/')}/models",
                           headers={"Authorization": f"Bearer {api_key}"})
            r.raise_for_status()
            payload = r.json()
            data = payload.get("data", payload) if isinstance(payload, dict) else payload
            ids = sorted({m.get("id") for m in data
                          if isinstance(m, dict) and m.get("id")})
            return {"models": ids, "base_url": base_url,
                    "error": "" if ids else "未返回模型列表"}
    except Exception as e:
        return {"models": [], "error": str(e)[:200]}


def chat(messages: list[dict], *, json_mode: bool = False,
         temperature: float = 0, max_tokens: int = 2000) -> Optional[str]:
    """调用 LLM，返回 assistant 的 content 字符串；未配置/失败返回 None。"""
    cfg = ai_config()
    if not cfg["api_key"]:
        return None
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=60) as client:
            r = client.post(
                f"{cfg['base_url'].rstrip('/')}/chat/completions",
                json=payload, headers=headers,
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
    except Exception as e:
        log(f"【AI】LLM 调用失败（{cfg['provider']}/{cfg['model']}）：{e}", "warn")
        return None


def parse_json_object(content: Optional[str]) -> Optional[dict]:
    """容错解析 LLM 返回的 JSON 对象：自动剥离 ```json ... ``` Markdown 代码块与前后杂音。"""
    if not content:
        return None
    import json
    import re
    txt = content.strip()
    # 剥离 ```json ... ``` 或 ``` ... ```
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", txt, re.IGNORECASE)
    if m:
        txt = m.group(1).strip()
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    # 兜底：截取最外层 { ... }
    start, end = txt.find("{"), txt.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(txt[start:end + 1])
            return obj if isinstance(obj, dict) else None
        except Exception:
            pass
    return None
