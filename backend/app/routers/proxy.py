"""代理管理：代理池 CRUD + 连通性检测。"""
import time
from datetime import datetime, timezone

import requests
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.db import get_session
from app.models import ProxyItem

router = APIRouter(prefix="/api/proxy", tags=["proxy"])


class ProxyIn(BaseModel):
    name: str = ""
    protocol: str = "socks5"       # socks5/http
    host: str = ""
    port: int = 0
    username: str = ""
    password: str = ""
    status: str = "未检测"
    note: str = ""


def _proxy_dict(p: ProxyItem) -> dict:
    return {
        "id": p.id, "name": p.name, "protocol": p.protocol, "host": p.host,
        "port": p.port, "username": p.username,
        "has_password": bool(p.password),
        "password": "",  # 列表不返回明文密码；编辑留空保持原值
        "status": p.status, "latency_ms": p.latency_ms, "note": p.note,
        "last_check_at": p.last_check_at, "created_at": p.created_at,
    }


class ProxyConfigIn(BaseModel):
    enabled: bool = False


@router.get("/config")
def get_proxy_config():
    from app.services import proxy_pool
    return {"enabled": proxy_pool.is_enabled()}


@router.put("/config")
def set_proxy_config(payload: ProxyConfigIn):
    from app.services import proxy_pool
    return {"ok": True, "enabled": proxy_pool.set_enabled(payload.enabled)}


@router.get("")
def list_proxies(s: Session = Depends(get_session)):
    rows = s.exec(select(ProxyItem).order_by(ProxyItem.id.desc())).all()
    return {"total": len(rows), "items": [_proxy_dict(p) for p in rows]}


@router.post("")
def add_proxy(payload: ProxyIn, s: Session = Depends(get_session)):
    if not payload.host.strip() or payload.port <= 0:
        raise HTTPException(400, "代理地址和端口不能为空")
    proxy = ProxyItem(**payload.model_dump())
    s.add(proxy); s.commit(); s.refresh(proxy)
    return {"id": proxy.id, "ok": True}


@router.put("/{proxy_id}")
def update_proxy(proxy_id: int, payload: ProxyIn, s: Session = Depends(get_session)):
    proxy = s.get(ProxyItem, proxy_id)
    if not proxy:
        raise HTTPException(404, "代理不存在")
    for k, v in payload.model_dump(exclude={"id"}).items():
        if k == "password" and not (v or "").strip():
            continue  # 留空保持原有密码
        setattr(proxy, k, v)
    s.add(proxy); s.commit()
    return {"ok": True}


@router.delete("/{proxy_id}")
def delete_proxy(proxy_id: int, s: Session = Depends(get_session)):
    proxy = s.get(ProxyItem, proxy_id)
    if not proxy:
        raise HTTPException(404, "代理不存在")
    s.delete(proxy); s.commit()
    return {"ok": True}


def _check_one(proxy: ProxyItem) -> None:
    """检测单个代理的连通性和延迟。"""
    proto = proxy.protocol or "socks5"
    auth = ""
    if proxy.username:
        auth = f"{proxy.username}:{proxy.password or ''}@"
    proxy_url = f"{proto}://{auth}{proxy.host}:{proxy.port}"
    proxies = {"http": proxy_url, "https": proxy_url}
    start = time.time()
    try:
        r = requests.get("https://www.douyin.com/robots.txt",
                         proxies=proxies, timeout=10, verify=False,
                         headers={"User-Agent": "Mozilla/5.0"})
        latency = int((time.time() - start) * 1000)
        if r.status_code == 200:
            proxy.status = "可用"
            proxy.latency_ms = latency
        else:
            proxy.status = "不可用"
            proxy.latency_ms = 0
    except Exception:
        proxy.status = "不可用"
        proxy.latency_ms = 0
    proxy.last_check_at = datetime.now(timezone.utc)


@router.post("/{proxy_id}/check")
def check_proxy(proxy_id: int, s: Session = Depends(get_session)):
    proxy = s.get(ProxyItem, proxy_id)
    if not proxy:
        raise HTTPException(404, "代理不存在")
    _check_one(proxy)
    s.add(proxy); s.commit()
    return {"ok": proxy.status == "可用", "status": proxy.status,
            "latency_ms": proxy.latency_ms}


@router.post("/check-all")
def check_all_proxies(s: Session = Depends(get_session)):
    """线程池并发批量检测所有代理（避免串行阻塞超时）。"""
    from concurrent.futures import ThreadPoolExecutor
    rows = s.exec(select(ProxyItem)).all()
    if rows:
        with ThreadPoolExecutor(max_workers=min(8, len(rows))) as pool:
            list(pool.map(_check_one, rows))
        for p in rows:
            s.add(p)
        s.commit()
    available = len([p for p in rows if p.status == "可用"])
    return {"total": len(rows), "available": available, "unavailable": len(rows) - available}
