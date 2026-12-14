"""账号安全护栏与合规风控熔断服务（全链路最小风险配置）。

核心能力：
1. AI 辅助 + 人工触达模式（safety_assist_only，默认开启）：拦截全自动批量私信/群发/自动回复，
   引导用户复制 AI 话术人工触达或导出 Excel 人工跟进。
2. 私信双层硬配额：全局单日上限（默认 10 条/日，硬封顶 ≤30）+ 每小时上限（默认 5 条/小时）
   + 最小发送间隔硬底线（默认 60 秒）。
3. 采集限流保护：单日作品硬上限（默认 30 个）+ 单次关键词/链接/作者截断 + 3~6s 礼貌间隔。
4. 挂机监控保护：默认最大并发监控 1 个 + 单次最长挂机时长自动停止（默认 60 分钟）。
5. 遇风控 / 连续失败自动熔断 + 冷却期锁（默认 30 分钟）：命中风控词或连续失败 ≥2 次立刻熔断。
6. 作息时段保护（默认 08:00–22:00）：避免凌晨深夜执行自动/定时任务。
"""
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import case
from sqlmodel import Session, select, func

from app.db import engine
from app.models import SystemSetting, DMLog, BroadcastLog, Video, Lead
from app.schemas import log

RISK_PATTERNS = (
    "2483",
    "blocked",
    "kick",
    "session length",
    "invalid_request",
    "频控",
    "风控",
    "验证码",
    "频率过高",
    "操作频繁",
)

_COOLDOWN_UNTIL_KEY = "safety_cooldown_until"
_COOLDOWN_REASON_KEY = "safety_cooldown_reason"
HARD_MAX_DAILY_DM_CAP = 30  # 绝对硬封顶，防止误配成几百条

_state_lock = threading.Lock()
_outbound_owner: Optional[str] = None
_last_dm_sent_mono: float = 0.0


class RiskControlTripped(RuntimeError):
    """触发风控熔断时抛出的受控异常，用于立即终止当前批次任务。"""


def _read_settings_map() -> dict[str, str]:
    """只读取 safety_* 护栏设置，避免每次把 ai_api_key 等无关敏感设置读进内存。"""
    try:
        with Session(engine) as s:
            rows = s.exec(
                select(SystemSetting.key, SystemSetting.value)
                .where(SystemSetting.key.startswith("safety_"))
            ).all()
            return {k: v for k, v in rows}
    except Exception:
        return {}


def _read_setting(key: str) -> Optional[str]:
    """单键读取（is_assist_only 等高频判断不必读整张设置表）。"""
    try:
        with Session(engine) as s:
            return s.exec(
                select(SystemSetting.value).where(SystemSetting.key == key)
            ).first()
    except Exception:
        return None


def _write_setting(key: str, value: str) -> None:
    try:
        with Session(engine) as s:
            row = s.exec(select(SystemSetting).where(SystemSetting.key == key)).first()
            if row:
                row.value = value
            else:
                row = SystemSetting(key=key, value=value)
            s.add(row)
            s.commit()
    except Exception:
        pass


def _as_bool(raw: Optional[str], default: bool) -> bool:
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _as_int(raw: Optional[str], default: int, min_val: int = 0, max_val: Optional[int] = None) -> int:
    try:
        v = max(min_val, int(float(raw)))
        return min(v, max_val) if max_val is not None else v
    except (TypeError, ValueError):
        return default


def _as_float(raw: Optional[str], default: float, min_val: float = 0.0) -> float:
    try:
        return max(min_val, float(raw))
    except (TypeError, ValueError):
        return default


def get_guard_config(settings_map: Optional[dict] = None) -> dict:
    """读取当前生效的护栏配置。可传入已读好的 safety_* 设置表复用，避免重复查库。"""
    m = _read_settings_map() if settings_map is None else settings_map
    d_min = _as_float(m.get("safety_scrape_delay_min"), 3.0, 0.0)
    d_max = max(d_min, _as_float(m.get("safety_scrape_delay_max"), 6.0, 0.0))
    daily_dm = _as_int(m.get("safety_daily_dm_cap"), 10, 1, HARD_MAX_DAILY_DM_CAP)
    hourly_dm = _as_int(m.get("safety_hourly_dm_cap"), 5, 1, daily_dm)
    return {
        "assist_only": _as_bool(m.get("safety_assist_only"), True),
        "circuit_breaker": _as_bool(m.get("safety_circuit_breaker"), True),
        "active_hours_only": _as_bool(m.get("safety_active_hours_only"), True),
        "active_hour_start": _as_int(m.get("safety_active_hour_start"), 8, 0, 23),
        "active_hour_end": _as_int(m.get("safety_active_hour_end"), 22, 1, 24),
        "daily_dm_cap": daily_dm,
        "hourly_dm_cap": hourly_dm,
        "min_dm_interval_sec": _as_int(m.get("safety_min_dm_interval_sec"), 60, 0, 600),
        "max_consecutive_fails": _as_int(m.get("safety_max_consecutive_fails"), 2, 1, 10),
        "daily_scrape_cap": _as_int(m.get("safety_daily_scrape_cap"), 30, 1, 200),
        "cooldown_minutes": _as_int(m.get("safety_cooldown_minutes"), 30, 1, 1440),
        "max_monitors": _as_int(m.get("safety_max_monitors"), 1, 1, 5),
        "max_monitor_minutes": _as_int(m.get("safety_max_monitor_minutes"), 60, 1, 480),
        "max_keywords_per_run": _as_int(m.get("safety_max_keywords_per_run"), 3, 1, 10),
        "max_links_per_run": _as_int(m.get("safety_max_links_per_run"), 10, 1, 30),
        "max_videos_per_keyword": _as_int(m.get("safety_max_videos_per_keyword"), 20, 1, 50),
        "skip_missing_uid": _as_bool(m.get("safety_skip_missing_uid"), True),
        "auto_reply_poll_sec": _as_int(m.get("safety_auto_reply_poll_sec"), 60, 30, 600),
        "max_convs_per_poll": _as_int(m.get("safety_max_convs_per_poll"), 5, 1, 10),
        "scrape_delay_min": d_min,
        "scrape_delay_max": d_max,
    }


def is_assist_only() -> bool:
    return _as_bool(_read_setting("safety_assist_only"), True)


def is_circuit_breaker_enabled() -> bool:
    return _as_bool(_read_setting("safety_circuit_breaker"), True)


def check_active_hours(cfg: Optional[dict] = None) -> tuple[bool, str]:
    """检查当前是否处于正常作息时段（避免深夜自动化特征，兼容跨日窗口）。"""
    cfg = get_guard_config() if cfg is None else cfg
    if not cfg["active_hours_only"]:
        return True, ""
    now_hour = datetime.now().astimezone().hour
    start_h, end_h = cfg["active_hour_start"], cfg["active_hour_end"]
    if start_h < end_h:
        allowed = start_h <= now_hour < end_h
    elif start_h > end_h:
        allowed = now_hour >= start_h or now_hour < end_h
    else:
        allowed = True
    if allowed:
        return True, ""
    return False, f"当前非正常作息时段（仅允许 {start_h:02d}:00–{end_h:02d}:00 运行任务），已暂停以降低风控"


def seconds_until_quiet_hours(now_local: Optional[datetime] = None) -> Optional[float]:
    """计算距离进入非作息（夜间静默）时段的剩余秒数。
    - 未启用作息保护或全天窗口：返回 None；
    - 当前已处于非作息时段：返回 0.0；
    - 否则返回距离 active_hour_end 整点的剩余秒数。"""
    cfg = get_guard_config()
    if not cfg["active_hours_only"]:
        return None
    start_h, end_h = cfg["active_hour_start"], cfg["active_hour_end"]
    if start_h == end_h:
        return None
    now = now_local or datetime.now().astimezone()
    now_h = now.hour
    if start_h < end_h:
        if not (start_h <= now_h < end_h):
            return 0.0
        if end_h == 24:
            end_dt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            end_dt = now.replace(hour=end_h, minute=0, second=0, microsecond=0)
        return max(0.0, (end_dt - now).total_seconds())
    # 跨日窗口（如 20:00 ~ 次日 08:00）
    if not (now_h >= start_h or now_h < end_h):
        return 0.0
    if now_h >= start_h:
        end_dt = (now + timedelta(days=1)).replace(hour=end_h, minute=0, second=0, microsecond=0)
    else:
        end_dt = now.replace(hour=end_h, minute=0, second=0, microsecond=0)
    return max(0.0, (end_dt - now).total_seconds())


def get_active_monitor_count() -> int:
    """统计全局正在运行的挂机监控总数（直播间 + 粉丝群合并计数）。"""
    total = 0
    try:
        from app.services import live_monitor
        total += len(live_monitor.monitor_manager.monitors)
    except Exception:
        pass
    try:
        from app.services import fan_group_monitor
        total += len(fan_group_monitor.fan_group_manager.monitors)
    except Exception:
        pass
    return total


def try_acquire_outbound(owner: str) -> tuple[bool, str]:
    """全局外发单飞互斥锁：同一时刻只允许一个批量私信或群发任务运行，防止并发绕过时/日配额。"""
    global _outbound_owner
    with _state_lock:
        if _outbound_owner is not None and _outbound_owner != owner:
            return False, f"已有外发任务运行中（{_outbound_owner}），请等待完成后再启动，避免并发翻倍触发频控"
        _outbound_owner = owner
        return True, ""


def release_outbound(owner: str) -> None:
    """释放全局外发单飞锁。"""
    global _outbound_owner
    with _state_lock:
        if _outbound_owner == owner:
            _outbound_owner = None


def get_outbound_owner() -> Optional[str]:
    with _state_lock:
        return _outbound_owner


def record_dm_sent() -> None:
    """记录最近一次成功发送私信/消息的单调时间戳，用于最小发送间隔护栏。"""
    global _last_dm_sent_mono
    with _state_lock:
        _last_dm_sent_mono = time.monotonic()


def check_dm_interval() -> tuple[bool, int]:
    """核验距离上次成功发送是否满足最小发送间隔（safety_min_dm_interval_sec）。"""
    floor = _as_int(_read_setting("safety_min_dm_interval_sec"), 60, 0, 600)
    if floor <= 0:
        return True, 0
    with _state_lock:
        last = _last_dm_sent_mono
    if last <= 0:
        return True, 0
    elapsed = time.monotonic() - last
    if elapsed < floor:
        return False, max(1, int(floor - elapsed + 0.999))
    return True, 0


def reset_runtime_guards() -> None:
    """重置内存态运行时锁/计时器（用于测试隔离或服务关闭）。"""
    global _outbound_owner, _last_dm_sent_mono
    with _state_lock:
        _outbound_owner = None
        _last_dm_sent_mono = 0.0


def already_contacted(uid: str = "", sec_uid: str = "") -> bool:
    """跨渠道统一去重：检查该目标是否已在任意渠道（私信 DMLog / 任意广播计划 BroadcastLog）成功触达过。"""
    u = str(uid or "").strip()
    su = str(sec_uid or "").strip()
    if not u and not su:
        return False
    with Session(engine) as s:
        # 补全同用户的 uid / sec_uid 关联，避免一处用 uid、一处用 sec_uid 漏去重
        lead_ids: list[int] = []
        if u:
            matched = s.exec(select(Lead).where(Lead.uid == u)).all()
            for ld in matched:
                lead_ids.append(ld.id)
                if not su and ld.sec_uid:
                    su = ld.sec_uid
        if su:
            matched = s.exec(select(Lead).where(Lead.sec_uid == su)).all()
            for ld in matched:
                if ld.id not in lead_ids:
                    lead_ids.append(ld.id)
                if not u and ld.uid:
                    u = str(ld.uid).strip()

        keys = [k for k in (u, su) if k]
        if keys:
            if s.exec(select(DMLog.id).where(DMLog.status == "成功", DMLog.sec_uid.in_(keys))).first() is not None:
                return True
            if s.exec(select(BroadcastLog.id).where(BroadcastLog.status == "成功", BroadcastLog.target_uid.in_(keys))).first() is not None:
                return True
        if lead_ids:
            if s.exec(select(DMLog.id).where(DMLog.status == "成功", DMLog.lead_id.in_(lead_ids))).first() is not None:
                return True
    return False


def is_blacklisted_target(uid: str = "", sec_uid: str = "") -> bool:
    """检查目标是否已被标记为黑名单线索。"""
    u = str(uid or "").strip()
    su = str(sec_uid or "").strip()
    if not u and not su:
        return False
    with Session(engine) as s:
        if u and s.exec(select(Lead.id).where(Lead.uid == u, Lead.status == "黑名单")).first() is not None:
            return True
        if su and s.exec(select(Lead.id).where(Lead.sec_uid == su, Lead.status == "黑名单")).first() is not None:
            return True
    return False


def random_scrape_delay() -> float:
    cfg = get_guard_config()
    if cfg["scrape_delay_max"] <= 0:
        return 0.0
    return round(random.uniform(cfg["scrape_delay_min"], cfg["scrape_delay_max"]), 2)


def detect_risk_signal(text: Optional[str]) -> Optional[str]:
    """检测错误或返回文本中是否包含典型风控/频控信号，命中则返回触发词。"""
    if not text:
        return None
    low = str(text).lower()
    for pat in RISK_PATTERNS:
        if pat in low:
            return pat
    return None


def _today_utc() -> datetime:
    local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return local_midnight.astimezone(timezone.utc)


def _count_dm_since(since_utc: datetime, s: Optional[Session] = None) -> int:
    if s is not None:
        return _count_dm_since_in(s, since_utc)
    with Session(engine) as session:
        return _count_dm_since_in(session, since_utc)


def _count_dm_since_in(s: Session, since_utc: datetime) -> int:
    dm_cnt = s.exec(
        select(func.count(DMLog.id)).where(
            DMLog.status == "成功", DMLog.sent_at >= since_utc
        )
    ).first() or 0
    bc_cnt = s.exec(
        select(func.count(BroadcastLog.id)).where(
            BroadcastLog.status == "成功", BroadcastLog.sent_at >= since_utc
            )
    ).first() or 0
    return int(dm_cnt) + int(bc_cnt)


def _dm_used_pair(s: Session, today_utc: datetime, hour_ago_utc: datetime) -> tuple[int, int]:
    """一次会话内用条件聚合同时算今日/近 1 小时已发数（每张表 1 条查询而非 2 条）。"""
    # 凌晨时近 1 小时窗口会跨到昨日，取两窗口较早者为下界再条件聚合，避免漏计
    since = min(today_utc, hour_ago_utc)

    def _pair(model):
        row = s.exec(
            select(
                func.coalesce(func.sum(case((model.sent_at >= today_utc, 1), else_=0)), 0),
                func.coalesce(func.sum(case((model.sent_at >= hour_ago_utc, 1), else_=0)), 0),
            ).where(model.status == "成功", model.sent_at >= since)
        ).first()
        return (int(row[0] or 0), int(row[1] or 0)) if row else (0, 0)

    dm_day, dm_hour = _pair(DMLog)
    bc_day, bc_hour = _pair(BroadcastLog)
    return dm_day + bc_day, dm_hour + bc_hour


def daily_dm_used() -> int:
    """统计本地自然日内已成功发送的私信总数（DMLog + BroadcastLog）。"""
    return _count_dm_since(_today_utc())


def hourly_dm_used() -> int:
    """统计最近 60 分钟内已成功发送的私信总数。"""
    since_utc = datetime.now(timezone.utc) - timedelta(hours=1)
    return _count_dm_since(since_utc)


def check_daily_dm_quota() -> tuple[bool, int, int]:
    """检查全局单日私信硬配额。返回 (是否允许继续, 今日已发, 单日上限)。"""
    cap = get_guard_config()["daily_dm_cap"]
    used = daily_dm_used()
    return used < cap, used, cap


def check_hourly_dm_quota() -> tuple[bool, int, int]:
    """检查全局每小时私信硬配额。返回 (是否允许继续, 近1小时已发, 每小时上限)。"""
    cap = get_guard_config()["hourly_dm_cap"]
    used = hourly_dm_used()
    return used < cap, used, cap


def check_dm_quotas() -> tuple[bool, str]:
    """综合核验单日 + 每小时私信硬配额（配置只读一次、计数共用一个会话）。"""
    cfg = get_guard_config()
    with Session(engine) as s:
        d_used, h_used = _dm_used_pair(
            s, _today_utc(), datetime.now(timezone.utc) - timedelta(hours=1)
        )
    if d_used >= cfg["daily_dm_cap"]:
        return False, f"已达到全局单日私信硬上限（{d_used}/{cfg['daily_dm_cap']}），今日不再发送"
    if h_used >= cfg["hourly_dm_cap"]:
        return False, f"已达到每小时私信硬上限（{h_used}/{cfg['hourly_dm_cap']}），请 1 小时后再发以降低频控风险"
    return True, ""


def daily_scrape_used() -> int:
    """统计本地自然日内已采集入库的作品数。"""
    today_utc = _today_utc()
    with Session(engine) as s:
        cnt = s.exec(
            select(func.count(Video.id)).where(Video.collected_at >= today_utc)
        ).first() or 0
    return int(cnt)


def check_daily_scrape_quota() -> tuple[bool, int, int]:
    """检查全局单日采集硬配额。返回 (是否允许继续, 今日已采作品数, 单日上限)。"""
    cap = get_guard_config()["daily_scrape_cap"]
    used = daily_scrape_used()
    return used < cap, used, cap


def get_cooldown_status(settings_map: Optional[dict] = None) -> dict:
    """查询当前是否处于熔断冷却期。可传入已读好的 safety_* 设置表复用。"""
    m = _read_settings_map() if settings_map is None else settings_map
    until_ts = _as_float(m.get(_COOLDOWN_UNTIL_KEY), 0.0, 0.0)
    now = time.time()
    remain_sec = max(0, int(until_ts - now))
    active = remain_sec > 0
    return {
        "active": active,
        "remaining_seconds": remain_sec,
        "remaining_minutes": round(remain_sec / 60, 1) if active else 0,
        "reason": m.get(_COOLDOWN_REASON_KEY, "") if active else "",
    }


def clear_cooldown() -> dict:
    """手动解除冷却期。"""
    _write_setting(_COOLDOWN_UNTIL_KEY, "0")
    _write_setting(_COOLDOWN_REASON_KEY, "")
    log("【安全护栏】已手动解除熔断冷却期", "info")
    return {"ok": True, "cooldown": get_cooldown_status()}


def trip_circuit_breaker(module: str, reason: str) -> str:
    """触发风控熔断：记录错误日志、锁定冷却期并推送告警通知。"""
    mins = _as_int(_read_setting("safety_cooldown_minutes"), 30, 1, 1440)
    until_ts = time.time() + mins * 60
    _write_setting(_COOLDOWN_UNTIL_KEY, str(int(until_ts)))
    _write_setting(_COOLDOWN_REASON_KEY, f"{module}: {reason[:120]}")
    msg = (
        f"【安全熔断·{module}】检测到风控/异常信号（{reason}），"
        f"已立即中止当前任务并进入 {mins} 分钟冷却保护期"
    )
    log(msg, "error")
    try:
        from app.services import notify
        notify.notify_error(msg)
    except Exception:
        pass
    return msg


def get_safety_summary() -> dict:
    """返回完整安全护栏态势（供看板与设置页展示）。

    设置表只读一次（且只读 safety_*），私信/采集计数共用一个会话，
    避免此前 summary 内 5 次重复读设置 + 多次开会话查配额。
    """
    settings_map = _read_settings_map()
    cfg = get_guard_config(settings_map)
    today_utc = _today_utc()
    with Session(engine) as s:
        dm_used, h_used = _dm_used_pair(
            s, today_utc, datetime.now(timezone.utc) - timedelta(hours=1)
        )
        sc_used = int(s.exec(
            select(func.count(Video.id)).where(Video.collected_at >= today_utc)
        ).first() or 0)
    in_hours, hours_msg = check_active_hours(cfg)
    return {
        **cfg,
        "daily_dm_used": dm_used,
        "hourly_dm_used": h_used,
        "daily_scrape_used": sc_used,
        "in_active_hours": in_hours,
        "active_hours_msg": hours_msg,
        "active_monitors": get_active_monitor_count(),
        "outbound_busy": get_outbound_owner() is not None,
        "cooldown": get_cooldown_status(settings_map),
    }
