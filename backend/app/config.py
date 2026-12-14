"""全局配置：从环境变量/.env 读取。"""
import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent  # backend/
# APP_DATA_DIR 可把运行数据（数据库等）指向隔离目录，供测试/冒烟使用，避免触碰真实 data/。
DATA_DIR = Path(os.getenv("APP_DATA_DIR") or BASE_DIR / "data").expanduser()
if not DATA_DIR.is_absolute():
    DATA_DIR = (BASE_DIR / DATA_DIR).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(BASE_DIR / ".env")
# 也兼容从项目根目录运行
if not os.getenv("DEEPSEEK_API_KEY"):
    load_dotenv(BASE_DIR.parent / ".env")


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


class Settings:
    # DeepSeek
    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "").strip()
    deepseek_base_url: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    deepseek_model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

    # 私信护栏
    dm_max_per_run: int = _int("DM_MAX_PER_RUN", 10)
    dm_delay_min: int = _int("DM_DELAY_MIN", 30)
    dm_delay_max: int = _int("DM_DELAY_MAX", 90)

    # 抖音
    storage_state_path: Path = BASE_DIR / os.getenv(
        "DOUYIN_STORAGE_STATE", "data/storage_state.json"
    ).replace("backend/", "").replace("backend\\", "")
    max_comments_per_video: int = _int("MAX_COMMENTS_PER_VIDEO", 50)

    # 运行
    enable_scheduler: bool = _bool("ENABLE_SCHEDULER", False)
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = _int("PORT", 8000)

    # 数据库（DATABASE_URL 可覆盖，供测试指向临时库）
    db_url: str = os.getenv("DATABASE_URL") or f"sqlite:///{DATA_DIR / 'app.db'}"

    # 通用默认配置（行业无关；关键词/竞品/产品名由使用者在「系统设置」按自身场景填写）
    default_keywords: list = []
    default_competitor_authors: list = []
    default_dm_template: str = (
        "您好{nickname}，看到您在相关话题下的讨论，我们这边有对应的方案，"
        "方便的话给您简单介绍一下？"
    )

    # 行业无关的默认提示词（{product} 在调用时替换为系统设置的 product_name）
    default_product_name: str = "我们的产品"
    default_dm_mode: str = "固定模板"   # 固定模板 / AI生成
    default_intent_prompt: str = (
        "# 目标客户 意图识别 Prompt\n\n"
        "你是一个**精准营销意图识别**引擎。任务：判断一条抖音评论的发布者，"
        "是否是 **{product}** 的潜在目标客户。\n\n"
        "## 背景知识\n\n"
        "**{product}** 是一款产品/服务。请综合评论上下文，判断发布者是否属于该产品的"
        "目标客群（从业者、潜在采购者、或表达明确需求/痛点的人）。\n\n"
        "## 正向意向信号（命中越多、分越高）\n\n"
        "1. **询价/比价**：多少钱、价格、贵、便宜、收费、套餐、免费试用、预算、报价\n"
        "2. **对竞品不满 / 迁移意向**：抱怨现有方案太卡/太贵/难用、想换、有没有替代、哪个好\n"
        "3. **身份信号**：自称该行业从业者、商家、工作室、接单、做相关业务\n"
        "4. **业务需求**：直接表达需要该类产品能解决的问题/功能\n"
        "5. **显式意向**：提到 {product}、询问 {product} 怎么样/多少钱/和XX比\n\n"
        "## 负向信号（直接判 is_target=false，低分）\n\n"
        "- 纯表情、无意义字符（哈哈哈、第一、🤣🤣）\n"
        "- 互粉互赞、求关注、求回关、加微信等营销号\n"
        "- 明显无关行业（除非语境匹配目标客群）\n"
        "- 同行/官方/客服账号的推广\n\n"
        "## 评分标准（intent_score 0-100）\n\n"
        "- **高(≥70)**：含明确询价、迁移意向、或显式询问 {product}，且身份/需求匹配\n"
        "- **中(45-69)**：有咨询/需求/对比，但意向未明确\n"
        "- **低(20-44)**：弱相关、泛兴趣\n"
        "- **否(<20)**：负向或无关\n\n"
        "## 输出格式（严格 JSON，不要输出任何额外文字）\n\n"
        "```json\n"
        "{\n  \"results\": [\n    {\n      \"id\": \"评论id原样回传\",\n"
        "      \"is_target\": true,\n      \"intent_score\": 82,\n"
        "      \"intent_level\": \"高\",\n      \"signals\": [\"询价\", \"身份\"],\n"
        "      \"reason\": \"评论询问价格并自述从业者身份，属于高意向客户\"\n    }\n  ]\n}\n```\n\n"
        "注意：`id` 必须与输入完全一致原样回传；`intent_level` 只能是 高/中/低/否 之一。"
    )
    default_dm_gen_prompt: str = (
        "你是 {product} 的获客助手。根据用户的抖音评论，撰写一条简短自然的私信，"
        "吸引对方了解 {product}。\n"
        "要求：30-60 字；称呼对方昵称（{nickname}）；像真人说话、不硬广；"
        "针对评论内容给一个钩子（对方提痛点就接痛点）；只输出私信正文，不要解释。\n"
        "严格按 JSON 输出："
        "{\"messages\":[{\"lead_id\":<原样回传>,\"text\":\"<私信正文>\"}]}，"
        "对每个用户都要给出一条。"
    )


settings = Settings()


# AI 厂商预设（均兼容 OpenAI 的 /chat/completions 与 /models 接口）
AI_VENDORS: dict = {
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1"},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1"},
    "glm": {"label": "智谱 GLM", "base_url": "https://open.bigmodel.cn/api/paas/v4"},
    "qwen": {"label": "通义千问", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    "kimi": {"label": "Moonshot Kimi", "base_url": "https://api.moonshot.cn/v1"},
    "custom": {"label": "自定义", "base_url": ""},
}


def has_deepseek() -> bool:
    """是否已配置 AI（DB 设置优先，回退 .env）。函数名保留以兼容旧调用方。"""
    from sqlmodel import Session, select
    try:
        from app.db import engine
        from app.models import SystemSetting
        with Session(engine) as s:
            row = s.exec(select(SystemSetting).where(SystemSetting.key == "ai_api_key")).first()
            if row and row.value:
                return True
    except Exception:
        pass
    return bool(settings.deepseek_api_key)
