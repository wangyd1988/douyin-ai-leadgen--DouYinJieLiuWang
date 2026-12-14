"""Playwright 浏览器管理：登录态、单例、stealth。

- login(): 非 headless 弹窗扫码 → 检测 sessionid → 保存 storage_state
- get_context(): 复用登录态打开 headless 上下文供抓取
"""
import asyncio
from typing import Optional

from app.config import settings
from app.schemas import log

_playwright = None
_browser = None
_lock = asyncio.Lock()


def _has_login_cookie(cookies: list[dict]) -> bool:
    names = {c.get("name") for c in cookies}
    # 抖音 web 登录后会种 sessionid / sessionid_ss
    return bool(names & {"sessionid", "sessionid_ss", "sid_guard"})


def storage_exists() -> bool:
    return settings.storage_state_path.exists()


async def login(timeout: int = 120) -> dict:
    """打开可见浏览器让用户扫码登录，成功后保存登录态（带锁防重复弹窗，自动释放 Playwright）。"""
    from playwright.async_api import async_playwright
    if _lock.locked():
        log("【登录】已有登录窗口正在运行，请在已打开的浏览器中扫码", "warn")
        return {"logged_in": False, "busy": True}
    async with _lock:
        pw = await async_playwright().start()
        browser = None
        context = None
        logged = False
        try:
            log("【登录】已打开抖音登录窗口，请在浏览器中扫码登录…", "info")
            browser = await pw.chromium.launch(headless=False, args=["--start-maximized"])
            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
            )
            page = await context.new_page()
            await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")

            for _ in range(timeout // 3):
                await asyncio.sleep(3)
                try:
                    cookies = await context.cookies()
                    if _has_login_cookie(cookies):
                        logged = True
                        break
                except Exception:
                    break

            settings.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
            await context.storage_state(path=str(settings.storage_state_path))
        finally:
            if context:
                try:
                    await context.close()
                except Exception:
                    pass
            if browser:
                try:
                    await browser.close()
                except Exception:
                    pass
            try:
                await pw.stop()
            except Exception:
                pass

        # 刷新 dm_api 内存凭证缓存
        try:
            from app.services import dm_api
            dm_api.clear_auth_cache()
        except Exception:
            pass

        if logged:
            log("【登录】扫码登录成功，登录态已保存", "info")
        else:
            log("【登录】未检测到登录态（可能超时或需手动确认），已保存当前状态", "warn")
        return {"logged_in": logged, "storage": str(settings.storage_state_path)}


async def check_login() -> bool:
    """快速校验：用已存登录态打开抖音，看是否仍登录。"""
    if not storage_exists():
        return False
    from playwright.async_api import async_playwright
    pw = await async_playwright().start()
    try:
        browser = await pw.chromium.launch(headless=True)
        ctx = await browser.new_context(storage_state=str(settings.storage_state_path))
        try:
            cookies = await ctx.cookies("https://www.douyin.com")
            return _has_login_cookie(cookies)
        finally:
            await ctx.close(); await browser.close()
    finally:
        await pw.stop()


async def get_context(headless: bool = True):
    """获取带登录态的浏览器上下文（抓取用）。调用方负责 close。"""
    from playwright.async_api import async_playwright
    pw = await async_playwright().start()
    browser = await pw.chromium.launch(
        headless=headless,
        args=["--disable-blink-features=AutomationControlled"],
    )
    kwargs = dict(
        viewport={"width": 1366, "height": 900},
        user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    )
    if storage_exists():
        kwargs["storage_state"] = str(settings.storage_state_path)
    from app.services import proxy_pool
    pw_proxy = proxy_pool.get_playwright_proxy()
    if pw_proxy:
        kwargs["proxy"] = pw_proxy
    ctx = await browser.new_context(**kwargs)
    # 注入 stealth
    await ctx.add_init_script(
        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
        "window.chrome={runtime:{}};"
    )
    return pw, browser, ctx
