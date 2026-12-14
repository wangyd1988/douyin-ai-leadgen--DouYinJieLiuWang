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
    # 附带当前激活账号或模板的 uid（供消息页判断自己发出的消息）
    uid = ""
    try:
        from app.services import message_service, dm_api
        acc = message_service._get_active_account()
        if acc and acc.get("uid"):
            uid = str(acc["uid"])
        else:
            st = dm_api.template_status()
            if st.get("my_uid"):
                uid = str(st["my_uid"])
    except Exception:
        pass
    return {"storage_exists": has, "logged_in": logged, "uid": uid}
