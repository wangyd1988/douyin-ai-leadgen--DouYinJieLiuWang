"""ORM 模型。"""
from datetime import datetime, timezone
from typing import Optional
from sqlmodel import SQLModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Group(SQLModel, table=True):
    """分组：按业务线/品类隔离监控规则。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    keywords_a: str = ""      # 强意向关键词，| 分隔
    keywords_b: str = ""      # 中等意向关键词
    competitor_authors: str = ""
    created_at: datetime = Field(default_factory=_now)


class Video(SQLModel, table=True):
    """抖音作品（待筛选 / 监控中 / 已暂停）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    aweme_id: str = Field(index=True)
    title: str = ""
    cover: str = ""
    author_nickname: str = ""
    author_sec_uid: str = ""
    digg_count: int = 0
    comment_count: int = 0
    create_time: int = 0           # 抖音原始时间戳(秒)
    source: str = "关键词"          # 关键词/链接/作者/模拟
    collect_keyword: str = ""      # 采集时命中的关键词/作者
    video_url: str = ""
    group_id: Optional[int] = Field(default=None, foreign_key="group.id")
    status: str = "待筛选"          # 待筛选/监控中/已暂停
    monitor_rounds: int = 0
    last_comment_count: int = 0
    last_lead_count: int = 0
    last_mined_at: Optional[datetime] = None
    collected_at: datetime = Field(default_factory=_now)


class Comment(SQLModel, table=True):
    """评论（一级/二级）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: Optional[int] = Field(default=None, foreign_key="video.id", index=True)
    cid: str = Field(index=True)
    text: str = ""
    nickname: str = ""
    sec_uid: str = Field(index=True)
    uid: str = ""
    douyin_id: str = ""
    digg_count: int = 0
    ip_region: str = ""
    reply_to: str = ""             # 二级评论的回复目标 cid
    create_time: int = 0
    is_competitor: bool = False    # 同行评论标记
    is_scored: bool = Field(default=False, index=True)  # 是否已打分，避免重复调用 LLM
    collected_at: datetime = Field(default_factory=_now)


class Lead(SQLModel, table=True):
    """线索：被 AI 识别为潜在目标客户的评论用户。⭐核心输出"""
    id: Optional[int] = Field(default=None, primary_key=True)
    comment_id: Optional[int] = Field(default=None, foreign_key="comment.id")
    video_id: Optional[int] = Field(default=None, foreign_key="video.id")
    group_id: Optional[int] = Field(default=None, foreign_key="group.id")
    sec_uid: str = Field(index=True)
    uid: str = ""                  # 数字 uid(采集评论时已拿到，发私信直接用，免再查 www /profile/other)
    nickname: str = ""
    douyin_id: str = ""
    avatar: str = ""
    comment_text: str = ""
    source_video_title: str = ""
    source_author: str = ""
    ip_region: str = ""
    intent_score: int = 0           # 0-100
    intent_level: str = "低"        # 高/中/低/否
    ai_signals: str = ""            # JSON 字符串
    ai_reason: str = ""
    scored_by: str = "ai"           # ai/keyword
    status: str = "待处理"          # 待处理/已私信/已忽略/黑名单
    dm_sent_at: Optional[datetime] = None
    note: str = ""
    collected_at: datetime = Field(default_factory=_now)


class DMLog(SQLModel, table=True):
    """私信发送记录。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    lead_id: Optional[int] = Field(default=None, foreign_key="lead.id")
    target_uid: str = ""
    sec_uid: str = Field(index=True)
    nickname: str = ""
    message: str = ""
    status: str = "成功"            # 成功/失败/待人工核实/跳过/干跑
    error: str = ""
    dry_run: bool = False
    sent_at: datetime = Field(default_factory=_now)


class SmartPlan(SQLModel, table=True):
    """智能计划：无人值守自动采集/暂停/补充。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = ""
    group_id: Optional[int] = Field(default=None, foreign_key="group.id")
    source_config: str = ""        # JSON: 关键词/作者 + 数量/时间/排序
    filter_config: str = ""        # JSON: 包含关键词/最低点赞/最低评论/发布时间
    pause_rules: str = ""          # JSON: 连续N轮无新评论/线索则暂停
    replenish_rules: str = ""      # JSON: 阈值/间隔/上限
    enabled: bool = True
    last_run_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=_now)


class RunLog(SQLModel, table=True):
    """系统运行日志（数据看板实时展示）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    level: str = "info"            # info/warn/error
    message: str = ""
    created_at: datetime = Field(default_factory=_now, index=True)


class SystemSetting(SQLModel, table=True):
    """键值对系统设置。"""
    key: str = Field(primary_key=True)
    value: str = ""


# ============================================================
# dy信通侧：账号 / 代理 / 卡片 / 会话 / 消息 / 自动回复 / 广播 / 敏感词
# ============================================================

class Account(SQLModel, table=True):
    """私信账号（多账号 Cookie 池）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    uid: str = Field(index=True)
    sec_uid: str = ""
    short_id: str = ""
    douyin_id: str = ""
    nickname: str = ""
    avatar: str = ""
    cookies: str = ""                # JSON: [{name,value,...}]
    status: str = "正常"             # 正常/异常/禁用/过期
    remark: str = ""
    last_active_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=_now)


class ProxyItem(SQLModel, table=True):
    """代理池条目。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = ""
    protocol: str = "socks5"         # socks5/http
    host: str = ""
    port: int = 0
    username: str = ""
    password: str = ""
    status: str = "未检测"           # 未检测/可用/不可用
    latency_ms: int = 0
    last_check_at: Optional[datetime] = None
    note: str = ""
    created_at: datetime = Field(default_factory=_now)


class DMCard(SQLModel, table=True):
    """私信图文卡片。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = ""
    desc: str = ""
    cover_url: str = ""
    link_url: str = ""
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Conversation(SQLModel, table=True):
    """会话列表（拉取后缓存，供消息页展示）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    account_id: Optional[int] = Field(default=None, foreign_key="account.id")
    conversation_id: str = Field(index=True)
    conversation_short_id: int = 0
    participant_uid: str = ""
    participant_sec_uid: str = ""
    participant_nickname: str = ""
    participant_avatar: str = ""
    last_message: str = ""
    last_message_time: int = 0
    unread_count: int = 0
    updated_at: datetime = Field(default_factory=_now)


class Message(SQLModel, table=True):
    """消息（双向，缓存用于自动回复/消息页）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    account_id: Optional[int] = Field(default=None, foreign_key="account.id")
    conversation_id: str = Field(index=True)
    server_msg_id: int = 0
    client_msg_id: str = ""
    message_type: int = 0
    message_type_name: str = ""
    content: str = ""                # 原始 JSON content
    content_parsed: str = ""         # 解析后文本
    direction: int = 0               # 0=发出 1=收到
    sender_uid: str = ""
    sender_nickname: str = ""
    send_time: int = 0
    status: int = 0                  # 0=发送中 1=成功 2=失败
    media_path: str = ""
    created_at: datetime = Field(default_factory=_now)


class AutoReplyRule(SQLModel, table=True):
    """自动回复规则。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = ""
    match_type: str = "关键词"       # 关键词/正则/AI/全部
    keywords: str = ""               # JSON: ["关键词1", ...]（关键词/正则模式）
    reply_content: str = ""          # 回复文本
    reply_card_id: Optional[int] = Field(default=None, foreign_key="dmcard.id")
    enabled: bool = True
    priority: int = 0                # 数值越大越优先
    hit_count: int = 0
    last_hit_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=_now)


class BroadcastPlan(SQLModel, table=True):
    """广播（群发）计划。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = ""
    account_ids: str = ""            # JSON: [1,2,3] 账号轮换
    target_type: str = "线索"        # 线索/直播线索/粉丝群线索/手动输入
    target_filter: str = ""          # JSON: 筛选条件
    target_uids: str = ""            # JSON: 手动输入的 uid 列表
    message_template: str = ""       # 话术模板，支持 {nickname} 变量
    card_id: Optional[int] = Field(default=None, foreign_key="dmcard.id")
    interval_min: int = 30           # 发送间隔（秒）
    interval_max: int = 60
    daily_limit: int = 100           # 每日发送上限
    total_sent: int = 0
    total_success: int = 0
    total_fail: int = 0
    status: str = "待启动"           # 待启动/发送中/已完成/已暂停
    last_run_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=_now)


class BroadcastLog(SQLModel, table=True):
    """广播发送明细。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    plan_id: Optional[int] = Field(default=None, foreign_key="broadcastplan.id")
    account_id: Optional[int] = Field(default=None, foreign_key="account.id")
    account_nickname: str = ""
    target_uid: str = ""
    target_nickname: str = ""
    message: str = ""
    status: str = "待发送"           # 待发送/待人工核实/成功/失败/跳过
    error: str = ""
    sent_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=_now)


class SensitiveWord(SQLModel, table=True):
    """敏感词（违禁词过滤）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    word: str = Field(index=True)
    level: str = "拦截"              # 拦截/替换
    replacement: str = "*" * 3
    enabled: bool = True
    hit_count: int = 0
    created_at: datetime = Field(default_factory=_now)


# ============================================================
# dy截流王侧：直播间监控 / 粉丝群监控
# ============================================================

class LiveRoom(SQLModel, table=True):
    """直播间监控配置。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    room_id: str = Field(index=True)
    web_rid: str = ""
    anchor_name: str = ""
    anchor_sec_uid: str = ""
    status: str = "已停止"           # 监控中/已停止/连接断开
    filter_config: str = ""          # JSON: {keywords, blacklist, ...}
    use_global_filter: bool = True
    last_live_time: Optional[datetime] = None
    total_messages: int = 0
    total_leads: int = 0
    last_error: str = ""
    created_at: datetime = Field(default_factory=_now)


class LiveMessageLog(SQLModel, table=True):
    """直播间消息日志（弹幕/进场/点赞）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    room_id: str = Field(index=True)
    user_uid: str = ""
    user_nickname: str = ""
    message: str = ""
    message_type: str = "弹幕"       # 弹幕/进场/点赞/关注
    create_time: int = 0
    hit_keyword: str = ""
    is_lead: bool = False
    created_at: datetime = Field(default_factory=_now)


class LiveLead(SQLModel, table=True):
    """直播间线索。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    room_id: str = Field(index=True)
    anchor_name: str = ""
    user_uid: str = ""
    user_sec_uid: str = ""
    user_nickname: str = ""
    user_avatar: str = ""
    message: str = ""
    message_type: str = "弹幕"
    hit_keyword: str = ""
    status: str = "待处理"           # 待处理/已私信/已忽略
    create_time: int = 0
    created_at: datetime = Field(default_factory=_now)


class FgAccount(SQLModel, table=True):
    """粉丝群监控账号。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    uid: str = Field(index=True)
    sec_uid: str = ""
    short_id: str = ""
    nickname: str = ""
    avatar: str = ""
    cookies: str = ""                # JSON
    status: str = "正常"
    remark: str = ""
    last_active_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=_now)


class FgGroup(SQLModel, table=True):
    """粉丝群（监控目标）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    group_id: str = Field(index=True)          # 群 id（conversation_short_id）
    conversation_id: str = ""
    group_name: str = ""
    group_icon: str = ""
    owner_uid: str = ""
    account_id: Optional[int] = Field(default=None, foreign_key="fgaccount.id")
    status: str = "已停止"            # 监控中/已停止
    filter_config: str = ""           # JSON
    use_global_filter: bool = True
    total_messages: int = 0
    total_leads: int = 0
    last_message_time: Optional[datetime] = None
    created_at: datetime = Field(default_factory=_now)


class FgLead(SQLModel, table=True):
    """粉丝群线索。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    group_id: str = Field(index=True)
    conversation_id: str = ""
    account_id: Optional[int] = Field(default=None, foreign_key="fgaccount.id")
    user_uid: str = ""
    user_sec_uid: str = ""
    user_nickname: str = ""
    user_avatar: str = ""
    message_text: str = ""
    message_type: str = ""            # 消息类型（文本/图片/表情等）
    raw_message: str = ""             # 原始消息
    server_message_id: int = 0
    message_time: int = 0
    hit_keyword: str = ""
    adopt_reason: str = ""
    status: str = "待处理"
    create_time: int = 0
    created_at: datetime = Field(default_factory=_now)


class FgMessageLog(SQLModel, table=True):
    """粉丝群消息日志。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    group_id: str = Field(index=True)
    conversation_id: str = ""
    account_id: Optional[int] = Field(default=None, foreign_key="fgaccount.id")
    user_uid: str = ""
    user_nickname: str = ""
    message: str = ""
    message_type: str = ""
    server_message_id: int = 0
    message_time: int = 0
    hit_keyword: str = ""
    is_lead: bool = False
    created_at: datetime = Field(default_factory=_now)


class FgGroupMemberSeen(SQLModel, table=True):
    """群成员去重记录（新成员发现）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    group_id: str = Field(index=True)
    user_uid: str = ""
    first_seen_at: datetime = Field(default_factory=_now)


class FgUserCache(SQLModel, table=True):
    """群成员用户信息缓存。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    uid: str = Field(index=True)
    sec_uid: str = ""
    nickname: str = ""
    avatar: str = ""
    short_id: str = ""
    signature: str = ""
    follower_count: int = 0
    following_count: int = 0
    cache_time: datetime = Field(default_factory=_now)
