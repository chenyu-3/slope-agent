from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from . import config


# 默认保存在本机 data/chat_model.json。环境变量仅用于把测试/演示实例的模型配置单独存放。
SETTINGS_FILE = Path(os.getenv("SLOPE_AGENT_CHAT_MODEL_SETTINGS_FILE", str(config.DATA_DIR / "chat_model.json"))).resolve()
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


class ModelSettingsError(ValueError):
    pass


def normalize_base_url(value: str) -> str:
    url = str(value or "").strip().rstrip("/")
    if url.lower().endswith("/chat/completions"):
        url = url[: -len("/chat/completions")].rstrip("/")
    return url


def is_local_url(base_url: str) -> bool:
    try:
        parsed = urlparse(base_url)
        return (parsed.hostname or "").lower() in _LOCAL_HOSTS
    except ValueError:
        return False


def _env_settings() -> dict:
    base_url = normalize_base_url(os.getenv("SLOPE_AGENT_LLM_BASE_URL", ""))
    api_key = os.getenv("SLOPE_AGENT_LLM_API_KEY", "").strip()
    model = os.getenv("SLOPE_AGENT_LLM_MODEL", "").strip()
    # 若没有单独的对话模型配置，但已启用华为云 MaaS，则复用其配置作为大模型对话后端。
    if not (base_url or api_key or model) and config.PROVIDER == "huawei_maas":
        base_url = normalize_base_url(config.HUAWEI_MAAS_BASE_URL)
        api_key = config.HUAWEI_MAAS_API_KEY
        model = config.HUAWEI_MAAS_MODEL
    enabled_env = os.getenv("SLOPE_AGENT_LLM_ENABLED", "").strip().lower()
    if enabled_env:
        enabled = enabled_env in {"1", "true", "yes", "on"}
    else:
        enabled = bool(base_url and model)
    try:
        timeout = max(5, min(300, int(os.getenv("SLOPE_AGENT_LLM_TIMEOUT", "75"))))
    except ValueError:
        timeout = 75
    try:
        temperature = max(0.0, min(1.5, float(os.getenv("SLOPE_AGENT_LLM_TEMPERATURE", "0.4"))))
    except ValueError:
        temperature = 0.4
    vision_engine = os.getenv("SLOPE_AGENT_VISION_ENGINE", "local").strip().lower()
    if vision_engine not in {"local", "llm"}:
        vision_engine = "local"
    return {"base_url": base_url, "api_key": api_key, "model": model, "enabled": enabled, "timeout": timeout, "temperature": temperature, "vision_engine": vision_engine, "source": "env" if (base_url or api_key or model) else "none"}


def get_settings() -> dict:
    """读取本地界面保存的设置（优先）或环境变量；返回值含密钥，只供服务端使用。"""
    if SETTINGS_FILE.is_file():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                base_url = normalize_base_url(raw.get("base_url", ""))
                vision_engine = str(raw.get("vision_engine") or "local").strip().lower()
                if vision_engine not in {"local", "llm"}:
                    vision_engine = "local"
                return {
                    "base_url": base_url,
                    "api_key": str(raw.get("api_key") or ""),
                    "model": str(raw.get("model") or "").strip(),
                    "enabled": bool(raw.get("enabled", False)),
                    "timeout": max(5, min(300, int(raw.get("timeout") or 75))),
                    "temperature": max(0.0, min(1.5, float(raw.get("temperature") if raw.get("temperature") is not None else 0.4))),
                    "vision_engine": vision_engine,
                    "source": "local_settings",
                }
        except (OSError, ValueError, TypeError):
            pass
    return _env_settings()


def friendly_provider_name(base_url: str) -> str:
    host = (urlparse(base_url).hostname or "").lower()
    if "deepseek" in host:
        return "DeepSeek"
    if "dashscope" in host or "aliyuncs" in host:
        return "通义千问 / 阿里云百炼"
    if "openai.com" in host:
        return "OpenAI"
    if "bigmodel" in host:
        return "智谱清言"
    if "modelarts" in host or "huaweicloud" in host:
        return "华为云 MaaS"
    if host in _LOCAL_HOSTS:
        return "本地模型（Ollama 等）"
    return "OpenAI 兼容模型服务"


def public_status() -> dict:
    """给前端的状态，只说明有没有密钥，绝不返回 API Key 或 Authorization。"""
    settings = get_settings()
    base_url, model, api_key = settings["base_url"], settings["model"], settings["api_key"]
    key_ok = bool(api_key) or (is_local_url(base_url) and bool(base_url))
    configured = bool(base_url and model and key_ok)
    active = bool(settings["enabled"] and configured)
    vision_engine = settings.get("vision_engine", "local")
    vision_active = bool(active and vision_engine == "llm")
    label = friendly_provider_name(base_url) if base_url else "未配置"
    if active and vision_active:
        detail = f"已启用 {label} · {model}，识图使用大模型视觉识别：原始截图和问题会发送给该模型服务，由模型完成文字识别和读数抽取。"
    elif active:
        detail = f"已启用 {label} · {model}。问题与识别文字会发送给该模型服务；原始截图仍只在本机 OCR，不会直接发给模型。"
    elif not base_url and not model:
        detail = "尚未配置大模型。当前由本地规则回答；填写服务地址、模型名称和 API Key 后即可启用。"
    elif not configured:
        detail = "配置不完整：需要服务地址、模型名称，以及远程服务的 API Key（本机 Ollama 可免密钥）。"
    else:
        detail = "大模型已配置但当前未启用，对话仍由本地规则回答。"
    return {
        "configured": configured,
        "enabled": bool(settings["enabled"]),
        "active": active,
        "base_url": base_url,
        "model": model,
        "has_api_key": bool(api_key),
        "needs_key": not is_local_url(base_url) if base_url else True,
        "local_endpoint": is_local_url(base_url) if base_url else False,
        "vision_engine": vision_engine,
        "vision_active": vision_active,
        "timeout": settings["timeout"],
        "temperature": settings["temperature"],
        "source": settings["source"],
        "provider_label": label,
        "detail": detail,
    }


def save_settings(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ModelSettingsError("模型设置格式不正确。")
    base_url = normalize_base_url(payload.get("base_url", ""))
    parsed = urlparse(base_url)
    if not base_url or parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ModelSettingsError("请填写以 http:// 或 https:// 开头的 OpenAI 兼容服务地址。")
    model = str(payload.get("model", "")).strip()
    if not model or len(model) > 160:
        raise ModelSettingsError("请填写模型名称（例如 deepseek-chat、qwen-plus 或 gpt-4o-mini）。")
    if len(base_url) > 500:
        raise ModelSettingsError("服务地址过长，请检查是否粘贴了多余内容。")
    try:
        timeout = int(payload.get("timeout", 75))
    except (TypeError, ValueError) as exc:
        raise ModelSettingsError("超时时间需要填写整数秒。") from exc
    if not 5 <= timeout <= 300:
        raise ModelSettingsError("超时时间请设置在 5 到 300 秒之间。")
    try:
        temperature = float(payload.get("temperature", 0.4))
    except (TypeError, ValueError) as exc:
        raise ModelSettingsError("温度需要填写 0 到 1.5 之间的数字。") from exc
    if not 0.0 <= temperature <= 1.5:
        raise ModelSettingsError("温度请设置在 0 到 1.5 之间（建议 0.4）。")
    enabled = bool(payload.get("enabled", True))
    existing = get_settings()
    vision_engine = str(payload.get("vision_engine", existing.get("vision_engine", "local")) or "local").strip().lower()
    if vision_engine not in {"local", "llm"}:
        raise ModelSettingsError("图片识别方式只能选择本机 OCR 或大模型视觉识别。")
    supplied_key = str(payload.get("api_key") or "").strip()
    if payload.get("clear_api_key"):
        api_key = ""
    elif supplied_key:
        api_key = supplied_key
    elif existing.get("api_key") and normalize_base_url(existing.get("base_url", "")) == base_url:
        # 同一服务地址留空表示保留原密钥；换了服务地址不会把旧密钥发给新服务。
        api_key = existing["api_key"]
    else:
        api_key = ""
    if supplied_key and (len(supplied_key) > 1000 or any(ch.isspace() for ch in supplied_key)):
        raise ModelSettingsError("API Key 不应包含空格或换行，请重新粘贴。")
    if enabled and not is_local_url(base_url) and not api_key:
        raise ModelSettingsError("这个远程服务需要 API Key。请填写密钥，或把服务地址改为本机 Ollama 等本地 OpenAI 兼容服务。")
    if vision_engine == "llm" and not enabled:
        raise ModelSettingsError("要使用大模型识图，请同时勾选“启用大模型回答”；或者把图片识别方式改回本机 OCR。")
    if payload.get("test_before_save") and enabled:
        # 只是保存前校验可读性，不在这里请求网络；界面会保存后调用测试接口。
        pass
    data = {"base_url": base_url, "api_key": api_key, "model": model, "enabled": enabled, "timeout": timeout, "temperature": temperature, "vision_engine": vision_engine}
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="chat_model_", suffix=".tmp", dir=str(SETTINGS_FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp_name, 0o600)
        except OSError:
            pass
        os.replace(temp_name, SETTINGS_FILE)
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass
    return public_status()


def clear_saved_settings() -> dict:
    """删除界面保存的配置，回到环境变量/本地规则模式。不删除用户的 .env。"""
    try:
        SETTINGS_FILE.unlink()
    except FileNotFoundError:
        pass
    return public_status()
