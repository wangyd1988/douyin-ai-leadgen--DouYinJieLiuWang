"""ORM 模型。"""
from datetime import datetime
from typing import Optional
from sqlmodel import SQLModel, Field


def _now() -> datetime:
    return datetime.now()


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
    sec_uid: str = Field(index=True)
    nickname: str = ""
    message: str = ""
    status: str = "成功"            # 成功/失败/跳过/干跑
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
