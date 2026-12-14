"""Pydantic IO 模型 + 运行日志/事件总线。"""
import asyncio
import json
import threading
from datetime import datetime
from typing import Optional, Any
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.db import engine


# ---------------- 运行日志 + 事件总线 ----------------
class EventBus:
    """简单的线程安全内存事件总线，用于 SSE 推送运行日志。"""
    def __init__(self) -> None:
        self._subscribers: list[tuple[Optional[asyncio.AbstractEventLoop], asyncio.Queue]] = []
        self._lock = threading.Lock()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        with self._lock:
            self._subscribers.append((loop, q))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers = [(lp, item) for lp, item in self._subscribers if item is not q]

    @staticmethod
    def _safe_put(q: asyncio.Queue, payload: str) -> None:
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            # 队列满时丢最旧一条保最新日志（此前直接丢新日志，看板会停在旧消息上）
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    def publish(self, message: str, level: str = "info") -> None:
        # 写数据库（同步）
        try:
            with Session(engine) as s:
                from app.models import RunLog
                s.add(RunLog(level=level, message=message))
                s.commit()
        except Exception:
            pass
        # 推给 SSE 订阅者（支持从工作线程安全投递到事件循环）
        payload = json.dumps({
            "level": level, "message": message,
            "time": datetime.now().strftime("%H:%M:%S"),
        }, ensure_ascii=False)
        with self._lock:
            subscribers = list(self._subscribers)
        for loop, q in subscribers:
            try:
                if loop and not loop.is_closed():
                    loop.call_soon_threadsafe(self._safe_put, q, payload)
                else:
                    self._safe_put(q, payload)
            except Exception:
                pass


bus = EventBus()


def log(msg: str, level: str = "info") -> None:
    bus.publish(msg, level)


# ---------------- Schemas ----------------
class CollectKeywordIn(BaseModel):
    keywords: list[str]
    per_count: int = 20
    time_range: str = "不限"      # 不限/一天内/七天内/半年内
    duration: str = "不限"        # 不限/1分钟以内/1-5分钟/5分钟以上
    sort: str = "综合排序"        # 综合排序/最新发布/最多点赞
    group_id: Optional[int] = None


class CollectLinksIn(BaseModel):
    urls: list[str]
    group_id: Optional[int] = None


class CollectAuthorIn(BaseModel):
    author_urls: list[str]
    per_count: int = 20
    group_id: Optional[int] = None


class VideoFilterIn(BaseModel):
    title_kw: Optional[str] = None
    author_kw: Optional[str] = None
    min_digg: Optional[int] = None
    min_comment: Optional[int] = None
    days: Optional[int] = None


class IdsIn(BaseModel):
    ids: list[int] = Field(max_length=1000)


class LeadNoteIn(BaseModel):
    note: str = Field(default="", max_length=2000)


class LeadReanalyzeIn(BaseModel):
    ids: Optional[list[int]] = Field(default=None, max_length=1000)  # None=全部待处理
    only_unscored: bool = False


class DMSendIn(BaseModel):
    lead_ids: list[int]
    template: Optional[str] = None    # None=用系统设置默认
    confirm: bool = False             # 前端二次确认后置 True
    messages: Optional[dict[str, str]] = None  # 回传 preview 文案 {lead_id: 文案}，发送即所见


class DMPreviewIn(BaseModel):
    lead_ids: list[int]
    template: Optional[str] = None


class GroupIn(BaseModel):
    name: str
    keywords_a: str = ""
    keywords_b: str = ""
    competitor_authors: str = ""


class SmartPlanIn(BaseModel):
    name: str
    group_id: Optional[int] = None
    source_config: dict[str, Any] = {}
    filter_config: dict[str, Any] = {}
    pause_rules: dict[str, Any] = {}
    replenish_rules: dict[str, Any] = {}
    enabled: bool = True


class SettingsIn(BaseModel):
    settings: dict[str, Any]


class AIModelsIn(BaseModel):
    provider: Optional[str] = None    # None=用已保存
    api_key: Optional[str] = None     # None=用已保存
    base_url: Optional[str] = None    # None=按 provider 推断/已保存
