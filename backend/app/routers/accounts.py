"""账号管理：私信账号 Cookie 池 CRUD + 状态检查。"""
from datetime import datetime, timezone
from typing import Optional

import requests
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.db import get_session
from app.models import Account

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


class AccountIn(BaseModel):
    uid: str = ""
    sec_uid: str = ""
    short_id: str = ""
    douyin_id: str = ""
    nickname: str = ""
    avatar: str = ""
    cookies: str = ""          # JSON 字符串
    status: str = "正常"
    remark: str = ""


def _account_dict(a: Account) -> dict:
    return {
        "id": a.id, "uid": a.uid, "sec_uid": a.sec_uid, "short_id": a.short_id,
        "douyin_id": a.douyin_id, "nickname": a.nickname, "avatar": a.avatar,
        "has_cookies": bool((a.cookies or "").strip()),
        "cookies": "",  # 列表不暴露明文 Cookie；编辑时留空则保留原值
        "status": a.status, "remark": a.remark,
        "last_active_at": a.last_active_at, "created_at": a.created_at,
    }


@router.get("")
def list_accounts(s: Session = Depends(get_session)):
    rows = s.exec(select(Account).order_by(Account.id.desc())).all()
    return {"total": len(rows), "items": [_account_dict(a) for a in rows]}


@router.post("")
def add_account(payload: AccountIn, s: Session = Depends(get_session)):
    if not payload.uid.strip():
        raise HTTPException(400, "账号 uid 不能为空")
    exist = s.exec(select(Account).where(Account.uid == payload.uid)).first()
    if exist:
        raise HTTPException(400, f"账号 {payload.uid} 已存在")
    acc = Account(**payload.model_dump())
    s.add(acc); s.commit(); s.refresh(acc)
    return {"id": acc.id, "ok": True}


@router.put("/{account_id}")
def update_account(account_id: int, payload: AccountIn, s: Session = Depends(get_session)):
    acc = s.get(Account, account_id)
    if not acc:
        raise HTTPException(404, "账号不存在")
    uid = payload.uid.strip()
    if not uid:
        raise HTTPException(400, "账号 uid 不能为空")
    dup = s.exec(select(Account).where(Account.uid == uid, Account.id != account_id)).first()
    if dup:
        raise HTTPException(400, f"账号 {uid} 已存在")
    for k, v in payload.model_dump(exclude={"id"}).items():
        if k == "cookies" and not (v or "").strip():
            continue  # 留空保持原有 cookies 不被覆盖
        setattr(acc, k, uid if k == "uid" else v)
    s.add(acc); s.commit()
    return {"ok": True}


@router.delete("/{account_id}")
def delete_account(account_id: int, s: Session = Depends(get_session)):
    acc = s.get(Account, account_id)
    if not acc:
        raise HTTPException(404, "账号不存在")
    s.delete(acc); s.commit()
    return {"ok": True}


@router.post("/{account_id}/check")
def check_account(account_id: int, s: Session = Depends(get_session)):
    """检查账号 Cookie 是否有效（受熔断冷却、代理池与风控信号检测保护）。"""
    from app.services import safety_guard, proxy_pool
    cd = safety_guard.get_cooldown_status()
    if cd["active"]:
        return {
            "ok": False, "cooldown_active": True, "status": "冷却中",
            "message": f"当前处于熔断冷却保护期（剩余约 {cd['remaining_minutes']} 分钟），暂不检测账号",
        }
    acc = s.get(Account, account_id)
    if not acc:
        raise HTTPException(404, "账号不存在")
    try:
        cookies = {c["name"]: c["value"] for c in __import__("json").loads(acc.cookies)}
    except Exception:
        acc.status = "异常"
        acc.remark = "cookies 格式错误"
        s.add(acc); s.commit()
        return {"ok": False, "status": "异常", "message": "cookies 格式错误"}

    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://www.douyin.com/",
        }
        r = requests.get(
            "https://www.douyin.com/aweme/v1/web/im/user/info/",
            headers=headers, cookies=cookies,
            proxies=proxy_pool.get_requests_proxies(),
            timeout=10, verify=False,
        )
        data = r.json()
        if data.get("status_code") == 0:
            acc.status = "正常"
            acc.remark = ""
            acc.last_active_at = datetime.now(timezone.utc)
            s.add(acc); s.commit()
            return {"ok": True, "status": "正常", "message": "Cookie 有效"}
        err_msg = str(data.get("status_msg") or "Cookie 已过期，请重新登录")
        if safety_guard.is_circuit_breaker_enabled() and safety_guard.detect_risk_signal(err_msg):
            safety_guard.trip_circuit_breaker("账号检测", err_msg)
        acc.status = "过期"
        acc.remark = err_msg[:100]
        s.add(acc); s.commit()
        return {"ok": False, "status": "过期", "message": err_msg}
    except Exception as e:
        acc.status = "异常"
        acc.remark = str(e)[:100]
        s.add(acc); s.commit()
        return {"ok": False, "status": "异常", "message": str(e)}


@router.post("/{account_id}/activate")
def activate_account(account_id: int, s: Session = Depends(get_session)):
    """将账号设为当前使用的私信账号。"""
    acc = s.get(Account, account_id)
    if not acc:
        raise HTTPException(404, "账号不存在")
    # 写入系统设置
    from app.models import SystemSetting
    row = s.exec(select(SystemSetting).where(SystemSetting.key == "current_account_id")).first()
    if row:
        row.value = str(account_id)
    else:
        row = SystemSetting(key="current_account_id", value=str(account_id))
    s.add(row); s.commit()
    return {"ok": True, "account_id": account_id}
