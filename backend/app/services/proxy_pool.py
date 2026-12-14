"""统一代理池服务：按需轮换可用代理，供抓取 / 私信 / 消息 / Playwright 复用。"""
import threading
from typing import Optional

from sqlmodel import Session, select

from app.db import engine
from app.models import ProxyItem, SystemSetting

_lock = threading.Lock()
_rr_index = 0
_SETTING_KEY = "proxy_pool_enabled"


def is_enabled() -> bool:
    """代理池是否全局启用（默认关闭，需在代理管理页开启）。"""
    try:
        with Session(engine) as s:
            row = s.exec(select(SystemSetting).where(SystemSetting.key == _SETTING_KEY)).first()
            if row:
                return str(row.value).lower() in ("1", "true", "yes", "on")
    except Exception:
        pass
    return False


def set_enabled(enabled: bool) -> bool:
    with Session(engine) as s:
        row = s.exec(select(SystemSetting).where(SystemSetting.key == _SETTING_KEY)).first()
        val = "1" if enabled else "0"
        if row:
            row.value = val
        else:
            row = SystemSetting(key=_SETTING_KEY, value=val)
        s.add(row)
        s.commit()
    return enabled


def get_next_proxy() -> Optional[dict]:
    """轮换取一条状态为「可用」的代理；未启用或无可用代理时返回 None。"""
    global _rr_index
    if not is_enabled():
        return None
    try:
        with Session(engine) as s:
            rows = s.exec(
                select(ProxyItem)
                .where(ProxyItem.status == "可用")
                .order_by(ProxyItem.latency_ms.asc(), ProxyItem.id.asc())
            ).all()
            if not rows:
                return None
            with _lock:
                picked = rows[_rr_index % len(rows)]
                _rr_index += 1
            return {
                "id": picked.id,
                "protocol": (picked.protocol or "socks5").strip().lower(),
                "host": picked.host.strip(),
                "port": int(picked.port),
                "username": picked.username or "",
                "password": picked.password or "",
            }
    except Exception:
        return None


def get_requests_proxies() -> Optional[dict]:
    """返回 requests 库所需的 proxies 字典，未启用/无可用代理返回 None。"""
    p = get_next_proxy()
    if not p or not p["host"] or p["port"] <= 0:
        return None
    auth = f"{p['username']}:{p['password']}@" if p["username"] else ""
    proto = p["protocol"]
    # requests 对 socks5 使用 socks5h 让远端解析 DNS
    scheme = "socks5h" if proto == "socks5" else proto
    url = f"{scheme}://{auth}{p['host']}:{p['port']}"
    return {"http": url, "https": url}


def get_playwright_proxy() -> Optional[dict]:
    """返回 Playwright browser.new_context(proxy=...) 所需字典。"""
    p = get_next_proxy()
    if not p or not p["host"] or p["port"] <= 0:
        return None
    out = {"server": f"{p['protocol']}://{p['host']}:{p['port']}"}
    if p["username"]:
        out["username"] = p["username"]
        out["password"] = p["password"]
    return out
