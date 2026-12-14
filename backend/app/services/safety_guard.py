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
from __future__ import annotations

import math
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import case, or_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select, func

from app.config import DATA_DIR
from app.db import engine
from app.models import SystemSetting, DMLog, BroadcastLog, BroadcastPlan, Conversation, Video, Lead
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
COOLDOWN_KEYS = {_COOLDOWN_UNTIL_KEY, _COOLDOWN_REASON_KEY}
_cooldown_lock = threading.RLock()
_cooldown_fault = False
_fault_marker = DATA_DIR / ".cooldown-unconfirmed"
HARD_MAX_DAILY_DM_CAP = 30  # 绝对硬封顶，防止误配成几百条
PENDING_REVIEW = "待人工核实"
_RESERVED = ("成功", PENDING_REVIEW)
REVIEW_REASON = "发送结果或记录待人工核实，已停止外发，请勿重试"

_state_lock = threading.Lock()
_outbound_owner: Optional[tuple[str, object]] = None
_last_dm_sent_mono: float = 0.0


class RiskControlTripped(RuntimeError):
    """触发风控熔断时抛出的受控异常，用于立即终止当前批次任务。"""


class SafetyStateError(RuntimeError):
    """安全状态不可确认，禁止继续操作。"""


class OutboundStopped(SafetyStateError):
    """尚未进入发送步骤，拒绝本次操作。"""


class ReviewRequired(SafetyStateError):
    """发送步骤可能已执行，保留预记记录，禁止重试。"""


def _settings_in(s: Session) -> dict[str, str]:
    rows = s.exec(select(SystemSetting.key, SystemSetting.value)
                  .where(SystemSetting.key.startswith("safety_"))).all()
    return {k: v for k, v in rows}


def _read_settings_map() -> dict[str, str]:
    """只读取 safety_* 护栏设置，避免每次把 ai_api_key 等无关敏感设置读进内存。"""
    try:
        with Session(engine) as s:
            return _settings_in(s)
    except (SQLAlchemyError, OSError) as exc:
        raise SafetyStateError("安全设置读取失败，已停止操作") from exc


def _read_setting(key: str) -> Optional[str]:
    """单键读取（is_assist_only 等高频判断不必读整张设置表）。"""
    try:
        with Session(engine) as s:
            return s.exec(
                select(SystemSetting.value).where(SystemSetting.key == key)
            ).first()
    except (SQLAlchemyError, OSError) as exc:
        raise SafetyStateError("安全设置读取失败，已停止操作") from exc


def _as_bool(raw: Optional[str], default: bool) -> bool:
    if raw is None or raw == "":
        return default
    value = str(raw).strip().lower()
    if value not in ("1", "true", "yes", "on", "0", "false", "no", "off"):
        raise SafetyStateError("安全开关值无效，已停止操作")
    return value in ("1", "true", "yes", "on")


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
        "skip_missing_uid": True,  # 未知接收人不能在本地完成拒绝联系核验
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


def try_acquire_outbound(owner: str) -> tuple[Optional[object], str]:
    """名称仅作展示；每次占用返回独立凭据，同名任务也不允许重入。"""
    global _outbound_owner
    with _state_lock:
        if _outbound_owner is not None:
            return None, f"已有外发任务运行中（{_outbound_owner[0]}），已拒绝重叠请求"
        token = object()
        _outbound_owner = (owner, token)
        return token, ""


def release_outbound(token: object) -> None:
    """释放全局外发单飞锁。"""
    global _outbound_owner
    with _state_lock:
        if _outbound_owner is not None and _outbound_owner[1] is token:
            _outbound_owner = None


def get_outbound_owner() -> Optional[str]:
    with _state_lock:
        return _outbound_owner[0] if _outbound_owner else None


def record_dm_sent() -> None:
    """记录最近一次成功发送私信/消息的单调时间戳，用于最小发送间隔护栏。"""
    global _last_dm_sent_mono
    with _state_lock:
        _last_dm_sent_mono = time.monotonic()


def check_dm_interval() -> tuple[bool, int]:
    """核验距离上次成功发送是否满足最小发送间隔（safety_min_dm_interval_sec）。"""
    floor = _as_int(_read_setting("safety_min_dm_interval_sec"), 60, 0, 600)
    with Session(engine) as s:
        return _check_interval_in(s, floor)


def _check_interval_in(s: Session, floor: int) -> tuple[bool, int]:
    if floor <= 0:
        return True, 0
    with _state_lock:
        last = _last_dm_sent_mono
    elapsed = time.monotonic() - last if last > 0 else math.inf
    now = datetime.now(timezone.utc)
    for model in (DMLog, BroadcastLog):
        sent = s.exec(select(func.max(model.sent_at)).where(model.status.in_(_RESERVED))).one()
        if sent is not None:
            elapsed = min(elapsed, (now - sent.replace(tzinfo=timezone.utc)).total_seconds())
    if elapsed < floor:
        return False, max(1, int(floor - elapsed + 0.999))
    return True, 0


def reset_runtime_guards() -> None:
    """重置内存态运行时锁/计时器（用于测试隔离或服务关闭）。"""
    global _outbound_owner, _last_dm_sent_mono
    with _state_lock:
        _outbound_owner = None
        _last_dm_sent_mono = 0.0


def valid_target_uid(uid: str) -> bool:
    return bool(uid) and uid.isascii() and uid.isdigit() and not uid.startswith("0")


def _target_keys(s: Session, uid: str, sec_uid: str) -> tuple[set[str], list[int]]:
    keys = {str(v).strip() for v in (uid, sec_uid) if v and str(v).strip()}
    rows = s.exec(select(Lead.id, Lead.uid, Lead.sec_uid).where(
        or_(Lead.uid.in_(keys), Lead.sec_uid.in_(keys))
    )).all()
    for _, u, su in rows:
        keys.update(v for v in (u, su) if v)
    return keys, [row[0] for row in rows]


def already_contacted(uid: str = "", sec_uid: str = "") -> bool:
    """按本地可核实的接收人标识及关联线索跨渠道去重。"""
    with Session(engine) as s:
        keys, ids = _target_keys(s, uid, sec_uid)
        return _contacted(s, keys, ids)


def _contacted(s: Session, keys: set[str], ids: list[int], message: Optional[str] = None) -> bool:
    dm = select(DMLog.id).where(
        DMLog.status.in_(_RESERVED),
        or_(DMLog.sec_uid.in_(keys), DMLog.target_uid.in_(keys), DMLog.lead_id.in_(ids))
    )
    bc = select(BroadcastLog.id).where(
        BroadcastLog.status.in_(_RESERVED), BroadcastLog.target_uid.in_(keys)
    )
    if message is not None:
        dm = dm.where(func.substr(DMLog.message, 1, 200) == message[:200])
        bc = bc.where(BroadcastLog.message == message[:200])
    return s.exec(dm).first() is not None or s.exec(bc).first() is not None


def is_blacklisted_target(uid: str = "", sec_uid: str = "") -> bool:
    """检查目标是否已被标记为黑名单线索。"""
    with Session(engine) as s:
        keys, _ = _target_keys(s, uid, sec_uid)
        return _blacklisted(s, keys)


def _blacklisted(s: Session, keys: set[str]) -> bool:
    return s.exec(select(Lead.id).where(
        Lead.status == "黑名单", or_(Lead.uid.in_(keys), Lead.sec_uid.in_(keys))
    )).first() is not None


def mark_lead_sent(s: Session, lead_id: int) -> None:
    """让数据库在实际更新时判断状态，防止旧快照覆盖刚提交的黑名单。"""
    s.execute(update(Lead).where(Lead.id == lead_id, Lead.status != "黑名单")
              .values(status="已私信", dm_sent_at=datetime.now(timezone.utc)))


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
            DMLog.status.in_(_RESERVED), DMLog.sent_at >= since_utc
        )
    ).first() or 0
    bc_cnt = s.exec(
        select(func.count(BroadcastLog.id)).where(
            BroadcastLog.status.in_(_RESERVED), BroadcastLog.sent_at >= since_utc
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
            ).where(model.status.in_(_RESERVED), model.sent_at >= since)
        ).first()
        return (int(row[0] or 0), int(row[1] or 0)) if row else (0, 0)

    dm_day, dm_hour = _pair(DMLog)
    bc_day, bc_hour = _pair(BroadcastLog)
    return dm_day + bc_day, dm_hour + bc_hour


def daily_dm_used() -> int:
    """统计本地自然日内成功及待核实的配额占用。"""
    return _count_dm_since(_today_utc())


def hourly_dm_used() -> int:
    """统计最近 60 分钟内成功及待核实的配额占用。"""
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


def _has_pending(s: Session) -> bool:
    return any(s.exec(select(model.id).where(model.status == PENDING_REVIEW)).first() is not None
               for model in (DMLog, BroadcastLog))


def check_dm_quotas() -> tuple[bool, str]:
    """综合核验单日 + 每小时私信硬配额（配置只读一次、计数共用一个会话）。"""
    cfg = get_guard_config()
    with Session(engine) as s:
        return _check_quotas_in(s, cfg)


def _check_quotas_in(s: Session, cfg: dict) -> tuple[bool, str]:
    if _has_pending(s):
        return False, REVIEW_REASON
    d_used, h_used = _dm_used_pair(s, _today_utc(), datetime.now(timezone.utc) - timedelta(hours=1))
    if d_used >= cfg["daily_dm_cap"]:
        return False, f"已达到全局单日私信硬上限（{d_used}/{cfg['daily_dm_cap']}），今日不再发送"
    if h_used >= cfg["hourly_dm_cap"]:
        return False, f"已达到每小时私信硬上限（{h_used}/{cfg['hourly_dm_cap']}），请 1 小时后再发以降低频控风险"
    return True, ""


def _check_outbound_in(s: Session, automatic: bool) -> None:
    settings = _settings_in(s)
    cfg = get_guard_config(settings)
    if automatic and cfg["assist_only"]:
        raise OutboundStopped("辅助模式已开启，禁止自动外发")
    if get_cooldown_status(settings)["active"]:
        raise OutboundStopped("熔断保护生效，已停止外发")
    in_hours, reason = check_active_hours(cfg)
    if not in_hours:
        raise OutboundStopped(reason)
    allowed, reason = _check_quotas_in(s, cfg)
    if not allowed:
        raise OutboundStopped(reason)
    if not _check_interval_in(s, cfg["min_dm_interval_sec"])[0]:
        raise OutboundStopped("未满足最小发送间隔，已停止外发")


def _check_plan(s: Session, plan_id: int) -> None:
    plan = s.get(BroadcastPlan, plan_id)
    if plan is None or plan.status != "发送中":
        raise OutboundStopped("计划已停止或不存在")
    used = s.exec(select(func.count(BroadcastLog.id)).where(
        BroadcastLog.plan_id == plan_id, BroadcastLog.status.in_(_RESERVED),
        BroadcastLog.sent_at >= _today_utc()
    )).one()
    if used >= plan.daily_limit:
        raise OutboundStopped("已达到计划每日上限，已停止外发")


def _conversation_target(s: Session, conversation_id: str, account_id: Optional[int]) -> Conversation:
    rows = s.exec(select(Conversation).where(Conversation.conversation_id == conversation_id).limit(2)).all()
    if not conversation_id.strip() or len(rows) != 1 or not account_id or rows[0].account_id != account_id:
        raise OutboundStopped("无法确认当前账号的唯一会话，已阻止发送")
    return rows[0]


def reserve_outbound(row: DMLog | BroadcastLog, *, lead_id: Optional[int] = None,
                     sec_uid: str = "", conversation_id: Optional[str] = None,
                     account_id: Optional[int] = None, auto_sender_uid: Optional[str] = None) -> None:
    """在任何可能产生外发的步骤前提交占位。SQLite 写锁只覆盖本地核验和预记。"""
    automatic = conversation_id is None or auto_sender_uid is not None
    try:
        with _cooldown_lock, Session(engine, expire_on_commit=False) as s:
            # 与其他进程争用 SQLite 写锁时直接拒绝，不排队等候。
            conn = s.connection()
            timeout = conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one()
            conn.exec_driver_sql("PRAGMA busy_timeout=0")
            try:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            finally:
                conn.exec_driver_sql(f"PRAGMA busy_timeout={int(timeout)}")
            _check_outbound_in(s, automatic)
            if isinstance(row, DMLog) and conversation_id is not None:
                participant = _conversation_target(s, conversation_id, account_id)
                row.target_uid = (participant.participant_uid or "").strip()
                row.sec_uid = sec_uid = (participant.participant_sec_uid or "").strip()
                row.nickname = participant.participant_nickname
                if automatic and auto_sender_uid != row.target_uid:
                    raise OutboundStopped("会话接收人与来信人不一致，已阻止发送")
            uid = row.target_uid
            if (uid and not valid_target_uid(uid)) or (not uid and (automatic or not sec_uid)):
                raise OutboundStopped("无法确认接收人，已停止外发")
            if lead_id is not None:
                lead = s.get(Lead, lead_id)
                if not lead or lead.uid != uid or lead.sec_uid != sec_uid or lead.status == "黑名单":
                    raise OutboundStopped("线索已变更或被拉黑，已停止外发")
            if isinstance(row, BroadcastLog):
                if row.plan_id is None:
                    raise OutboundStopped("缺少计划编号，已停止外发")
                _check_plan(s, row.plan_id)
            keys, ids = _target_keys(s, uid, sec_uid)
            if _blacklisted(s, keys):
                raise OutboundStopped("接收人已在黑名单，已停止外发")
            if _contacted(s, keys, ids, message=None if automatic else row.message):
                raise OutboundStopped("已触达或存在重复消息，已阻止重复外发")
            row.status = PENDING_REVIEW
            row.error = REVIEW_REASON
            row.sent_at = datetime.now(timezone.utc)
            s.add(row)
            s.flush()
            s.refresh(row)
            if row.status != PENDING_REVIEW or row.target_uid != uid:
                raise OutboundStopped("发送记录预存核验失败，已阻止外发")
            s.commit()
    except (SQLAlchemyError, OSError) as exc:
        raise OutboundStopped("无法核验或预存发送记录，已阻止外发") from exc


def finish_outbound(row: DMLog | BroadcastLog, *, lead_id: Optional[int] = None,
                    rejection: Optional[str] = None) -> None:
    """仅对明确结果结账。日志、线索和计划计数同事务提交，否则保留待核实状态。"""
    model = type(row)
    success = rejection is None
    try:
        with Session(engine) as s:
            result = s.execute(update(model).where(model.id == row.id, model.status == PENDING_REVIEW)
                               .values(status="成功" if success else "失败", error=(rejection or "")[:200],
                                       sent_at=datetime.now(timezone.utc)))
            if result.rowcount != 1:
                raise ReviewRequired(REVIEW_REASON)
            if success and lead_id is not None:
                mark_lead_sent(s, lead_id)
            if isinstance(row, BroadcastLog):
                plan = s.get(BroadcastPlan, row.plan_id)
                if plan is None:
                    raise ReviewRequired(REVIEW_REASON)
                plan.total_sent += 1
                if success:
                    plan.total_success += 1
                else:
                    plan.total_fail += 1
            s.commit()
    except (SQLAlchemyError, OSError, RuntimeError) as exc:
        raise ReviewRequired(REVIEW_REASON) from exc
    if success:
        record_dm_sent()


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
    with _cooldown_lock:
        m = _read_settings_map() if settings_map is None else settings_map
        try:
            _fault_marker.stat()
            fault = True
        except FileNotFoundError:
            fault = _cooldown_fault
        except OSError as exc:
            raise SafetyStateError("熔断停机标记读取失败，已停止操作") from exc
    reason = m.get(_COOLDOWN_REASON_KEY, "")
    try:
        until_ts = float(m.get(_COOLDOWN_UNTIL_KEY, "0"))
    except (TypeError, ValueError):
        until_ts = -1
    if (fault or not isinstance(reason, str) or len(COOLDOWN_KEYS.intersection(m)) == 1 or not math.isfinite(until_ts)
            or until_ts < 0 or bool(until_ts) != bool(reason.strip())):
        return {"active": True, "remaining_seconds": 0, "remaining_minutes": 0,
                "manual_stop": True, "reason": "熔断状态无法确认，已停机，需人工核实后解除"}
    remain_sec = max(0, math.ceil(until_ts - time.time()))
    active = remain_sec > 0
    return {
        "active": active,
        "remaining_seconds": remain_sec,
        "remaining_minutes": round(remain_sec / 60, 1) if active else 0,
        "reason": reason if active else "",
    }


def _save_cooldown(reason: str) -> int:
    """期限和原因同事务提交；失败停机不依赖故障中的数据库，也不随冷却时间自动解除。"""
    global _cooldown_fault
    with _cooldown_lock:
        try:
            mins = _as_int(_read_setting("safety_cooldown_minutes"), 30, 1, 1440) if reason else 0
            until = str(math.ceil(time.time() + mins * 60)) if reason else "0"
            with Session(engine) as s:
                s.merge(SystemSetting(key=_COOLDOWN_UNTIL_KEY, value=until))
                s.merge(SystemSetting(key=_COOLDOWN_REASON_KEY, value=reason))
                s.flush()
                saved = _settings_in(s)
                if saved.get(_COOLDOWN_UNTIL_KEY) != until or saved.get(_COOLDOWN_REASON_KEY) != reason:
                    raise SafetyStateError("熔断状态写入核验失败")
                s.commit()
            if not reason:
                _fault_marker.unlink(missing_ok=True)
                _cooldown_fault = False
            return mins
        except (SQLAlchemyError, OSError, RuntimeError, OverflowError) as exc:
            _cooldown_fault = True
            try:
                _fault_marker.touch()
            except OSError as marker_error:
                raise SafetyStateError("熔断及停机标记写入失败，仅本进程已停机，请立即人工核实") from marker_error
            raise SafetyStateError("熔断状态保存失败，已停机，需人工核实后解除") from exc


def clear_cooldown() -> dict:
    """手动解除冷却期。"""
    with _cooldown_lock:
        _save_cooldown("")
        status = get_cooldown_status()
        if status["active"]:
            raise SafetyStateError("熔断仍在生效，未确认解除")
    log("【安全护栏】已手动解除熔断冷却期", "info")
    return {"ok": True, "cooldown": status}


def trip_circuit_breaker(module: str, reason: str) -> str:
    """触发风控熔断：记录错误日志、锁定冷却期并推送告警通知。"""
    mins = _save_cooldown(f"{module}: {reason[:120]}")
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
        pending = _has_pending(s)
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
        "outbound_review_required": pending,
        "cooldown": get_cooldown_status(settings_map),
    }
