"""通知系统：钉钉 / 飞书 / 企业微信 webhook 推送。"""
import json
from datetime import datetime, timezone

import requests
from sqlmodel import Session, select

from app.db import engine
from app.models import SystemSetting
from app.schemas import log

requests.packages.urllib3.disable_warnings()


def _get_setting(key: str, default: str = "") -> str:
    with Session(engine) as s:
        row = s.exec(select(SystemSetting).where(SystemSetting.key == key)).first()
        return row.value if row else default


def send_dingtalk(webhook_url: str, title: str, content: str) -> bool:
    """发送钉钉机器人消息。"""
    try:
        payload = {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": f"### {title}\n\n{content}",
            },
        }
        r = requests.post(webhook_url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception:
        return False


def send_feishu(webhook_url: str, title: str, content: str) -> bool:
    """发送飞书机器人消息。"""
    try:
        payload = {
            "msg_type": "text",
            "content": {
                "text": f"【{title}】\n{content}",
            },
        }
        r = requests.post(webhook_url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception:
        return False


def send_wecom(webhook_url: str, title: str, content: str) -> bool:
    """发送企业微信机器人消息。"""
    try:
        payload = {
            "msgtype": "markdown",
            "markdown": {
                "content": f"## {title}\n{content}",
            },
        }
        r = requests.post(webhook_url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception:
        return False


def _send_all_channels(title: str, content: str, log_success: bool = False) -> None:
    """统一向已配置的钉钉 / 飞书 / 企业微信 Webhook 发送通知。"""
    dingtalk_url = _get_setting("notify_dingtalk_webhook")
    if dingtalk_url and send_dingtalk(dingtalk_url, title, content) and log_success:
        log("【通知】钉钉推送成功", "info")

    feishu_url = _get_setting("notify_feishu_webhook")
    if feishu_url and send_feishu(feishu_url, title, content) and log_success:
        log("【通知】飞书推送成功", "info")

    wecom_url = _get_setting("notify_wecom_webhook")
    if wecom_url and send_wecom(wecom_url, title, content) and log_success:
        log("【通知】企业微信推送成功", "info")


def _dispatch_async(title: str, content: str, log_success: bool = False) -> None:
    """后台线程推送，避免 Webhook 超时阻塞打分或熔断返回。"""
    import threading
    threading.Thread(
        target=_send_all_channels, args=(title, content, log_success), daemon=True
    ).start()


def notify_new_lead(lead_info: dict) -> None:
    """新线索通知：异步推送到配置的全部 webhook。"""
    title = "🆕 新线索"
    content_lines = [
        f"**昵称**: {lead_info.get('nickname', '')}",
        f"**评论**: {lead_info.get('comment_text', '')[:50]}",
        f"**意向**: {lead_info.get('intent_level', '')} ({lead_info.get('intent_score', 0)}分)",
        f"**来源**: {lead_info.get('source', '')}",
    ]
    _dispatch_async(title, "\n\n".join(content_lines), log_success=True)


def notify_new_work(work_info: dict) -> None:
    """新作品通知。"""
    title = "📹 发现新作品"
    content = f"**标题**: {work_info.get('title', '')}\n\n**作者**: {work_info.get('author', '')}"
    _dispatch_async(title, content)


def notify_error(error_msg: str) -> None:
    """错误/风控熔断通知：同步覆盖钉钉、飞书与企业微信全部已配渠道。"""
    title = "⚠️ 系统告警"
    content = error_msg[:300]
    _dispatch_async(title, content)
