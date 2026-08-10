"""私信发送：API 直连(imapi) + 安全护栏（去重/限频/二次确认/话术随机化/全量日志）。

实现：解析目标 uid → create_conversation → send_msg，直接打 imapi.douyin.com，
绕过 DOM 聊天面板渲染（rmc-nocaptcha 对 DOM 自动化的阻断）。
诚实边界：抖音 IM 接口另有频控/风控，密集自动化会被拒(INVALID_REQUEST/响应解析失败)。
护栏按账号安全保守设置（见 config: DM_MAX_PER_RUN/DM_DELAY_MIN/MAX）。"""
import asyncio
import json
import random
import time
from datetime import datetime
from typing import Optional

from sqlmodel import Session, select

from app.config import settings, has_deepseek
from app.db import engine
from app.models import Lead, DMLog
from app.schemas import log

# 话术随机化短语
_OPENERS = ["您好", "你好", "哈喽", "嗨"]
_CLOSERS = ["期待回复～", "方便的话回复下哦", "随时联系！", "祝生意兴隆～"]


def render_message(template: str, nickname: str) -> str:
    msg = template.replace("{nickname}", nickname or "您")
    # 轻微随机化：若模板不含固定开头，随机加招呼
    if not any(msg.startswith(o) for o in _OPENERS):
        msg = random.choice(_OPENERS) + "，" + msg
    if random.random() < 0.5:
        msg = msg.rstrip("。.!！?？") + random.choice(_CLOSERS)
    return msg


def _generate_dm_messages(leads: list[Lead]) -> dict:
    """AI 模式：按 dm_gen_prompt 批量为每个线索生成个性化私信。
    返回 {lead_id: 文案}；DeepSeek 未配置/失败/解析失败均返回 {}（调用方回退固定模板）。"""
    from app.services import llm
    with Session(engine) as s:
        prompt_tpl = _get_setting(s, "dm_gen_prompt", settings.default_dm_gen_prompt)
        product = _get_setting(s, "product_name", "")
    if not has_deepseek() or not leads:
        return {}
    items = [{"lead_id": ld.id, "nickname": ld.nickname or "您",
              "comment": (ld.comment_text or "")[:200]} for ld in leads]
    sys_prompt = prompt_tpl.replace("{product}", product)
    user = ("请为以下用户逐条生成私信，严格按指定JSON输出。用户列表：\n"
            + json.dumps(items, ensure_ascii=False))
    content = llm.chat([
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user},
    ], json_mode=True, max_tokens=2000)
    if not content:
        return {}
    try:
        data = json.loads(content)
        out = {}
        for m in data.get("messages", []):
            lid, txt = m.get("lead_id"), (m.get("text") or "").strip()
            if lid is not None and txt:
                out[int(lid)] = txt
        return out
    except Exception:
        log("【私信】AI 生成结果解析失败，回退固定模板", "warn")
        return {}


def _already_sent(sec_uid: str) -> bool:
    with Session(engine) as s:
        return s.exec(
            select(DMLog).where(DMLog.sec_uid == sec_uid, DMLog.status == "成功")
        ).first() is not None


async def _send_one(lead: Lead, message: str) -> tuple[bool, str]:
    """API 直连私信：建会话 → 发送。返回(成功, 原因)。
    优先用采集时已拿到的数字 lead.uid（跳过风控的 www /profile/other 解析）；
    uid 缺失才回退 resolve_uid。绕过 DOM 风控；受 IM 接口频控约束（密集操作可能被拒）。"""
    from app.services import dm_api
    uid = None
    if str(getattr(lead, "uid", "") or "").isdigit():
        uid = int(lead.uid)
        log(f"【私信·API】命中已采集 uid={uid} sec_uid={lead.sec_uid[:16]}…（跳过 www 解析）", "info")
    else:
        log(f"【私信·API】lead 无 uid，回退 www 解析 sec_uid={lead.sec_uid[:16]}…", "info")
        try:
            uid, _nick = dm_api.resolve_uid(lead.sec_uid)
        except Exception as e:
            return False, f"解析uid失败: {e}"
    log(f"【私信·API】uid={uid} → 发送", "info")
    ok, reason = dm_api.send_message(uid, message)
    return ok, reason


async def send_dm(lead_ids: list[int], template: Optional[str] = None,
                  confirm: bool = False, messages: Optional[dict] = None) -> dict:
    """对线索批量发送私信。返回统计。
    messages: 前端回传的 {lead_id: 文案}（通常来自 preview），有则直接用，避免重复生成/漂移。"""
    with Session(engine) as s:
        leads = s.exec(select(Lead).where(Lead.id.in_(lead_ids))).all()
        tmpl = template or _get_setting(s, "dm_template", settings.default_dm_template)
        dm_mode = _get_setting(s, "dm_mode", settings.default_dm_mode)
        if not confirm:
            log("【私信】未确认，已阻止发送（需前端二次确认）", "warn")
            return {"skipped": len(leads), "reason": "需二次确认"}

    # 前端回传的文案（JSON 键为字符串，统一转 int）
    msgs = {}
    if messages:
        try:
            msgs = {int(k): v for k, v in messages.items()}
        except Exception:
            msgs = {}

    # 模板预检：create/send 模板缺失或过期则整体跳过，给出明确指引（不进入发送循环）
    try:
        from app.services import dm_api
        dm_api.load_dm_templates()
    except Exception as e:
        log(f"【私信】模板不可用：{e}", "error")
        return {"success": 0, "fail": 0, "skipped": len(leads),
                "total": len(leads), "reason": str(e)}

    # 去重 + 限频
    todo, skipped = [], []
    for ld in leads:
        if _already_sent(ld.sec_uid):
            skipped.append((ld, "已发送过，去重跳过")); continue
        if ld.status == "黑名单":
            skipped.append((ld, "黑名单")); continue
        todo.append(ld)
    todo = todo[: settings.dm_max_per_run]

    log(f"【私信】准备真发：待发 {len(todo)}，跳过 {len(skipped)}", "info")
    # AI 模式且前端未回传文案时，现生成（兜底；正常路径前端会回传 preview 文案）
    ai_msgs = {}
    if dm_mode == "AI生成" and not msgs:
        ai_msgs = _generate_dm_messages(todo)
    success, fail = 0, 0

    for i, ld in enumerate(todo):
        if ld.id in msgs:
            msg = msgs[ld.id]
        elif ld.id in ai_msgs:
            msg = ai_msgs[ld.id]
        else:
            msg = render_message(tmpl, ld.nickname)
        try:
            ok, err = await _send_one(ld, msg)
            if ok:
                _record(ld, msg, status="成功")
                _mark_lead_sent(ld.id)
                success += 1
                log(f"【私信】✓ 已发送 → {ld.nickname}", "info")
            else:
                _record(ld, msg, status="失败", error=err)
                fail += 1
                log(f"【私信】✗ 失败 → {ld.nickname}：{err}", "warn")
        except Exception as e:
            _record(ld, msg, status="失败", error=str(e))
            fail += 1
        # 限频延迟
        if i < len(todo) - 1:
            delay = random.randint(settings.dm_delay_min, settings.dm_delay_max)
            log(f"【私信】等待 {delay}s 后发送下一条…", "info")
            await asyncio.sleep(delay)

    log(f"【私信】完成：成功 {success}，失败 {fail}，跳过 {len(skipped)}", "info")
    return {"success": success, "fail": fail, "skipped": len(skipped), "total": len(leads)}


def _record(ld: Lead, message: str, status: str, error: str = "") -> None:
    with Session(engine) as s:
        s.add(DMLog(lead_id=ld.id, sec_uid=ld.sec_uid, nickname=ld.nickname,
                    message=message, status=status, error=error, dry_run=False))
        s.commit()


def _mark_lead_sent(lead_id: int) -> None:
    with Session(engine) as s:
        ld = s.get(Lead, lead_id)
        if ld:
            ld.status = "已私信"; ld.dm_sent_at = datetime.now()
            s.add(ld); s.commit()


def _get_setting(s: Session, key: str, default: str) -> str:
    from app.models import SystemSetting
    row = s.exec(select(SystemSetting).where(SystemSetting.key == key)).first()
    return row.value if row else default


def preview_dm(lead_ids: list[int], template: Optional[str] = None) -> list[dict]:
    with Session(engine) as s:
        leads = s.exec(select(Lead).where(Lead.id.in_(lead_ids))).all()
        tmpl = template or _get_setting(s, "dm_template", settings.default_dm_template)
        dm_mode = _get_setting(s, "dm_mode", settings.default_dm_mode)
    # AI 生成模式：批量生成个性化文案；失败回退固定模板
    ai_msgs = {}
    if dm_mode == "AI生成":
        ai_msgs = _generate_dm_messages(leads)
        if ai_msgs:
            log(f"【私信】AI 已生成 {len(ai_msgs)} 条个性化文案", "info")
        else:
            log("【私信】AI 生成失败，本次回退固定模板", "warn")
    out = []
    for ld in leads:
        if ld.id in ai_msgs:
            msg, generated = ai_msgs[ld.id], True
        else:
            msg, generated = render_message(tmpl, ld.nickname), False
        out.append({
            "lead_id": ld.id, "nickname": ld.nickname, "sec_uid": ld.sec_uid,
            "message": msg, "generated": generated,
            "will_skip": _already_sent(ld.sec_uid) or ld.status == "黑名单",
        })
    return out
