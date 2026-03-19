import json
import os
from dotenv import load_dotenv

load_dotenv()

# ===== QQ空间配置 =====
QQ_NUMBER = os.getenv("QQ_NUMBER", "")

# ===== Notion配置 =====
NOTION_TOKEN = os.getenv("NOTION_TOKEN", "")
NOTION_DATABASE_ID = os.getenv("NOTION_DATABASE_ID", "")

# ===== 路径配置 =====
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
LOG_DIR = os.path.join(BASE_DIR, "logs")
COOKIES_FILE = os.path.join(DATA_DIR, "cookies.json")
SYNCED_FILE = os.path.join(DATA_DIR, "synced.json")

# ===== Cloudflare R2 配置 =====
R2_ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID", "")
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID", "")
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY", "")
R2_BUCKET_NAME = os.getenv("R2_BUCKET_NAME", "qzone-media")
R2_ENDPOINT_URL = os.getenv("R2_ENDPOINT_URL", "").strip()
if not R2_ENDPOINT_URL and R2_ACCOUNT_ID:
    R2_ENDPOINT_URL = f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
R2_PUBLIC_URL = os.getenv("R2_PUBLIC_URL", "")
R2_UPLOAD_VIDEOS = os.getenv("R2_UPLOAD_VIDEOS", "true").lower() in ("true", "1", "yes")
R2_ENABLED = os.getenv("R2_ENABLED", "true").lower() in ("true", "1", "yes")

# ===== AI 分析配置（Claude Code CLI）=====
CLAUDE_CLI_PATH = os.getenv("CLAUDE_CLI_PATH", "")  # 留空自动查找 PATH

# ===== AI 分类 & 标签（从 JSON 配置文件加载）=====
def _load_json_config(filename: str, default: dict) -> dict:
    path = os.path.join(BASE_DIR, filename)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default

_cat_config = _load_json_config("categories.json", {
    "categories": {
        "生活": "不属于其他分类的日常内容"
    },
    "default": "生活"
})

_tag_config = _load_json_config("tags.json", {
    "tags": {}
})

CATEGORIES = _cat_config.get("categories", {})
DEFAULT_CATEGORY = _cat_config.get("default", "生活")
TAGS = _tag_config.get("tags", {})

# ===== Notion 属性映射（适配不同 Notion 模板）=====
_props_config = _load_json_config("notion_properties.json", {
    "title": "title",
    "type": {"property": "type", "value": "Post"},
    "status": {"property": "status", "value": "Published"},
    "category": "category",
    "tags": "tags",
    "date": "date",
    "slug": "slug",
    "summary": "summary"
})
NOTION_PROPERTIES = _props_config

# ===== 同步配置 =====
MEDIA_DOWNLOAD_TIMEOUT = 30
PAGE_SIZE = 20
MAX_PAGES = 50
LIVE_PHOTO_MAX_DURATION = int(os.getenv("LIVE_PHOTO_MAX_DURATION", "3"))

FETCH_AFTER = os.getenv("FETCH_AFTER", "")
FETCH_BEFORE = os.getenv("FETCH_BEFORE", "")

# 确保目录存在
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)
