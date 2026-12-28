from __future__ import annotations

import os
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT_DIR / "static"


def _load_dotenv() -> None:
    """可选读取项目根目录 .env；不覆盖进程中已显式设置的环境变量。"""
    path = ROOT_DIR / ".env"
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()

DATA_DIR = Path(os.getenv("SLOPE_AGENT_DATA_DIR", str(ROOT_DIR / "data"))).resolve()
EVIDENCE_DIR = DATA_DIR / "evidence"
DB_PATH = Path(os.getenv("SLOPE_AGENT_DB_PATH", str(DATA_DIR / "demo.db"))).resolve()
UPLOADS_DIR = DATA_DIR / "uploads"
MAX_UPLOAD_BYTES = int(os.getenv("SLOPE_AGENT_MAX_UPLOAD_BYTES", str(8 * 1024 * 1024)))

APP_NAME = "边坡智析 Agent"
APP_SUBTITLE = "露天煤矿边坡监测 · 界面感知与预警闭环"

# offline：使用与真实界面截图逐项核对过的标注进行回放，不需要任何密钥。
# huawei_maas：通过 OpenAI 兼容协议调用华为云 ModelArts Studio（MaaS）多模态模型。
PROVIDER = os.getenv("SLOPE_AGENT_PROVIDER", "offline").strip().lower()

HUAWEI_MAAS_BASE_URL = os.getenv(
    "HUAWEI_MAAS_BASE_URL", "https://api.modelarts-maas.com/v1"
).rstrip("/")
HUAWEI_MAAS_API_KEY = os.getenv("HUAWEI_MAAS_API_KEY", "")
HUAWEI_MAAS_MODEL = os.getenv("HUAWEI_MAAS_MODEL", "")
HUAWEI_MAAS_TIMEOUT = int(os.getenv("HUAWEI_MAAS_TIMEOUT", "90"))

HOST = os.getenv("SLOPE_AGENT_HOST", "127.0.0.1")
PORT = int(os.getenv("SLOPE_AGENT_PORT", "8765"))


def provider_status() -> dict:
    """返回给前端的运行模式信息，不泄露任何密钥。"""
    if PROVIDER == "huawei_maas":
        configured = bool(HUAWEI_MAAS_BASE_URL and HUAWEI_MAAS_API_KEY and HUAWEI_MAAS_MODEL)
        return {
            "id": "huawei_maas",
            "label": "华为云 ModelArts Studio 多模态模式" if configured else "华为云模式（配置不完整）",
            "short": "华为云模型",
            "configured": configured,
            "detail": (
                f"OpenAI 兼容端点：{HUAWEI_MAAS_BASE_URL}；模型：{HUAWEI_MAAS_MODEL or '未设置'}"
                if configured
                else "缺少 HUAWEI_MAAS_BASE_URL / HUAWEI_MAAS_API_KEY / HUAWEI_MAAS_MODEL，将回退到离线回放。"
            ),
        }
    return {
        "id": "offline",
        "label": "离线回放模式",
        "short": "离线回放",
        "configured": True,
        "detail": "使用与公开界面截图人工核对过的结构化标注与可复现仿真时序，无需密钥，适合稳定演示。",
    }
