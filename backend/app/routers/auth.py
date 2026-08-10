"""抖音登录态。"""
import asyncio
from fastapi import APIRouter
from app.services import douyin_client
from app.schemas import log

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
async def login():
    """后台打开浏览器扫码登录（不阻塞响应）。"""
    asyncio.create_task(_do_login())
    return {"msg": "正在打开抖音登录窗口，请在浏览器中扫码…", "started": True}


async def _do_login():
    try:
        await douyin_client.login(timeout=150)
    except Exception as e:
        log(f"【登录】异常：{e}", "error")


@router.get("/status")
async def status(deep: bool = False):
    has = douyin_client.storage_exists()
    logged = has
    if deep and has:
        try:
            logged = await douyin_client.check_login()
        except Exception as e:
            logged = False
            log(f"【登录】校验失败：{e}", "warn")
    return {"storage_exists": has, "logged_in": logged}
