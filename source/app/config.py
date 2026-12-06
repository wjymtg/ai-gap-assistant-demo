"""集中配置：路径、环境变量、容量与算法阈值。

密钥只在本模块读取并保留在服务端进程内；任何 API 响应、日志、前端文件都不得包含它。
"""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent                      # 06-MVP/
PROJECT_ROOT = ROOT.parent                 # 项目根

DATA_DIR = Path(os.environ.get("MVP_DATA_DIR", ROOT / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
CACHE_DIR = DATA_DIR / "cache"
PAGE_CACHE_DIR = CACHE_DIR / "pages"
DB_PATH = Path(os.environ.get("MVP_DB_PATH", DATA_DIR / "app.db"))
WEB_DIR = ROOT / "web"

APP_MODE = os.environ.get("APP_MODE", "prod").strip().lower()
HOST = os.environ.get("MVP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MVP_PORT", "8777"))

# 语料目录（仅测试集导入使用；产品不内置文献库）
CORPUS_DIR = Path(os.environ.get("MVP_CORPUS_DIR", PROJECT_ROOT / "AI就业文献PDF"))

# 容量
MAX_PDF_MB = 100
MAX_PDF_PAGES = 300
MAX_PAPERS_PER_TASK = 100
MAX_TASK_BYTES = 1024 * 1024 * 1024
DISK_MIN_FREE_BYTES = 2 * 1024 * 1024 * 1024

# 解析 / OCR
TEXT_PAGE_MIN_CHARS = 30        # 少于此字符数视为无有效文本层，进入 OCR
OCR_DPI = 150
OCR_MIN_CONF = 0.70             # 页均置信度低于此为低质量 warning
JOURNAL_MIN_CONF = 0.60         # 低于此不展示期刊页码

# 分段 / LLM
CHUNK_PAGES = 8
CHUNK_OVERLAP = 1
TASK_TOKEN_LIMIT = 2_000_000
PRICE_PER_MILLION_TOKENS = 0.0  # 不硬编码价格；界面只显示 token
LLM_TIMEOUT_SECONDS = 120
LLM_MAX_RETRIES = 3             # 退避重试次数（总尝试 4 次；服务端偶发挂起）
LLM_MAX_TOKENS = 2400
PROMPT_VERSION = "p0-v2"
LLM_TEMPERATURE_EVIDENCE = 0.3  # 引句需逐字复制，略高于 0 以降低复述倾向

DEFAULT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


ANTHROPIC_BASE_URL = _env("ANTHROPIC_BASE_URL").rstrip("/")
ANTHROPIC_AUTH_TOKEN = _env("ANTHROPIC_AUTH_TOKEN")
ANTHROPIC_MODEL = _env("ANTHROPIC_MODEL", DEFAULT_MODEL)


def ensure_dirs() -> None:
    for p in (DATA_DIR, UPLOAD_DIR, CACHE_DIR, PAGE_CACHE_DIR):
        p.mkdir(parents=True, exist_ok=True)


def page_cache_path(sha256: str, page_no: int) -> Path:
    d = PAGE_CACHE_DIR / (sha256 or "unknown")
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{page_no}.png"
