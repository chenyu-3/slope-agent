from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import chat, config, llm, local_service, model_config
from app.db import Database
from tests.support import reset_demo_fixture as reset_demo
from app.server import make_server
from tests.test_local_vision import data_url_for, make_test_screenshot

DATA_DIR = ROOT / "data"
_LLM_ENV_KEYS = ("SLOPE_AGENT_LLM_BASE_URL", "SLOPE_AGENT_LLM_API_KEY", "SLOPE_AGENT_LLM_MODEL", "SLOPE_AGENT_LLM_ENABLED", "SLOPE_AGENT_LLM_TIMEOUT", "SLOPE_AGENT_LLM_TEMPERATURE")


def _remove_sqlite(path: Path) -> None:
    for candidate in (path, Path(str(path) + "-journal"), Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


class FakeModelHandler(BaseHTTPRequestHandler):
    """本地假 OpenAI 兼容服务，用来验证请求内容而不访问互联网。"""

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {}
        srv = self.server
        srv.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        srv.error_body = None
        if srv.error_code:
            message = f"invalid api key {self.headers.get('Authorization', '')}"
            payload = {"error": {"message": message, "type": "authentication_error"}}
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(srv.error_code)
        else:
            idx = min(len(srv.requests) - 1, len(srv.replies) - 1)
            payload = {"id": "fake-completion", "choices": [{"index": 0, "message": {"role": "assistant", "content": srv.replies[idx]}, "finish_reason": "stop"}]}
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args) -> None:
        return


class FakeModelServer:
    def __init__(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeModelHandler)
        self.httpd.daemon_threads = True
        self.httpd.requests = []
        self.httpd.replies = ["好的，这是大模型组织的回答。"]
        self.httpd.error_code = 0
        self.httpd.error_body = None
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"

    @property
    def requests(self) -> list[dict]:
        return self.httpd.requests

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


class IsolatedSettingsMixin:
    def _isolate_model_settings(self, suffix: str) -> None:
        self._orig_settings_file = model_config.SETTINGS_FILE
        self._orig_provider = config.PROVIDER
        self._saved_env = {k: os.environ.pop(k, None) for k in _LLM_ENV_KEYS}
        config.PROVIDER = "offline"
        model_config.SETTINGS_FILE = DATA_DIR / f"_test_model_{suffix}.json"
        model_config.SETTINGS_FILE.unlink(missing_ok=True)

    def _restore_model_settings(self) -> None:
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        model_config.SETTINGS_FILE = self._orig_settings_file
        config.PROVIDER = self._orig_provider
        for k in _LLM_ENV_KEYS:
            os.environ.pop(k, None)
        for k, v in self._saved_env.items():
            if v is not None:
                os.environ[k] = v


class ModelConfigTests(IsolatedSettingsMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._isolate_model_settings("config")

    def tearDown(self) -> None:
        self._restore_model_settings()

    def test_save_masks_key_enforces_same_host_policy_and_clear(self) -> None:
        initial = model_config.public_status()
        self.assertFalse(initial["configured"])
        self.assertFalse(initial["active"])
        with self.assertRaises(model_config.ModelSettingsError):
            model_config.save_settings({"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "", "enabled": True})
        status = model_config.save_settings({"base_url": "https://api.deepseek.com/v1/chat/completions/", "model": "deepseek-chat", "api_key": "sk-unit-test-secret", "enabled": True, "timeout": 60, "temperature": 0.3})
        self.assertTrue(status["configured"] and status["active"])
        self.assertEqual(status["base_url"], "https://api.deepseek.com/v1")
        self.assertEqual(status["provider_label"], "DeepSeek")
        self.assertTrue(status["has_api_key"])
        self.assertNotIn("api_key", status)
        self.assertNotIn("sk-unit-test-secret", json.dumps(status, ensure_ascii=False))
        # 同一地址留空表示保留密钥；换到新地址不能偷偷把旧服务的密钥发过去
        kept = model_config.save_settings({"base_url": "https://api.deepseek.com/v1", "model": "deepseek-reasoner", "api_key": "", "enabled": True})
        self.assertTrue(kept["has_api_key"])
        with self.assertRaises(model_config.ModelSettingsError) as ctx:
            model_config.save_settings({"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus", "api_key": "", "enabled": True})
        self.assertIn("API Key", str(ctx.exception))
        local = model_config.save_settings({"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "api_key": "", "enabled": True})
        self.assertTrue(local["active"])
        self.assertTrue(local["local_endpoint"])
        self.assertFalse(local["needs_key"])
        disabled = model_config.save_settings({"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "api_key": "sk-new-secret", "enabled": False})
        self.assertTrue(disabled["configured"])
        self.assertFalse(disabled["active"])
        self.assertFalse(disabled["enabled"])
        cleared = model_config.clear_saved_settings()
        self.assertFalse(cleared["configured"])
        self.assertFalse(model_config.SETTINGS_FILE.exists())

    def test_validation_errors_and_env_fallback(self) -> None:
        with self.assertRaises(model_config.ModelSettingsError):
            model_config.save_settings({"base_url": "ftp://example.com/v1", "model": "x", "api_key": "k"})
        with self.assertRaises(model_config.ModelSettingsError):
            model_config.save_settings({"base_url": "https://api.deepseek.com/v1", "model": "", "api_key": "k"})
        with self.assertRaises(model_config.ModelSettingsError):
            model_config.save_settings({"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "k", "timeout": 2})
        with self.assertRaises(model_config.ModelSettingsError):
            model_config.save_settings({"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "k", "temperature": 2.0})
        # 未在界面保存时支持环境变量；公开状态仍不包含密钥
        os.environ["SLOPE_AGENT_LLM_BASE_URL"] = "https://api.openai.com/v1"
        os.environ["SLOPE_AGENT_LLM_MODEL"] = "gpt-4o-mini"
        os.environ["SLOPE_AGENT_LLM_API_KEY"] = "sk-env-secret"
        status = model_config.public_status()
        self.assertEqual(status["source"], "env")
        self.assertTrue(status["active"])
        self.assertEqual(status["provider_label"], "OpenAI")
        self.assertNotIn("sk-env-secret", json.dumps(status, ensure_ascii=False))


class LlmClientTests(IsolatedSettingsMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._isolate_model_settings("client")
        self.fake = FakeModelServer()

    def tearDown(self) -> None:
        self.fake.close()
        self._restore_model_settings()

    def _save_active(self) -> dict:
        model_config.save_settings({"base_url": self.fake.base_url, "model": "fake-chat", "api_key": "sk-fake-secret", "temperature": 0.3, "timeout": 20, "enabled": True})
        return model_config.get_settings()

    def test_rewrite_sends_history_draft_auth_and_returns_text(self) -> None:
        settings = self._save_active()
        self.fake.httpd.replies = ["模型润色后的回答"]
        out = llm.rewrite_chat_reply(settings, [{"role": "user", "content": "之前问题"}, {"role": "assistant", "content": "之前回答"}], "现在怎么办？", "草稿：橙色预警，49.0 mm，必须人工确认。", "risk_assessment")
        self.assertEqual(out, "模型润色后的回答")
        req = self.fake.requests[0]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["headers"]["authorization"], "Bearer sk-fake-secret")
        self.assertEqual(req["body"]["model"], "fake-chat")
        self.assertAlmostEqual(req["body"]["temperature"], 0.3)
        self.assertEqual(req["body"]["max_tokens"], 1200)
        msgs = req["body"]["messages"]
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("边坡智析 AI 助手", msgs[0]["content"])
        self.assertEqual(msgs[1], {"role": "user", "content": "之前问题"})
        self.assertEqual(msgs[2], {"role": "assistant", "content": "之前回答"})
        self.assertIn("现在怎么办", msgs[-1]["content"])
        self.assertIn("verified_draft", msgs[-1]["content"])
        self.assertIn("橙色预警", msgs[-1]["content"])
        self.assertNotIn("sk-fake-secret", json.dumps(req["body"], ensure_ascii=False))

    def test_test_connection_success_and_http_errors_are_user_friendly_and_redacted(self) -> None:
        settings = self._save_active()
        self.fake.httpd.replies = ["连接成功"]
        reply, latency_ms = llm.test_chat_connection(settings)
        self.assertEqual(reply, "连接成功")
        self.assertGreaterEqual(latency_ms, 0)
        req = self.fake.requests[-1]
        self.assertEqual(req["body"]["max_tokens"], 16)
        self.assertEqual(req["body"]["temperature"], 0.0)
        for code, needle in [(401, "拒绝"), (403, "权限"), (404, "地址或模型名称"), (429, "频繁")]:
            with self.subTest(code=code):
                self.fake.httpd.error_code = code
                with self.assertRaises(llm.ModelError) as ctx:
                    llm.test_chat_connection(settings)
                self.assertIn(needle, str(ctx.exception))
                self.assertIn(str(code), str(ctx.exception))
                self.assertNotIn("sk-fake-secret", str(ctx.exception))
        self.fake.httpd.error_code = 0
        self.fake.httpd.replies = [""]
        with self.assertRaises(llm.ModelError):
            llm.test_chat_connection(settings)

    def test_deepseek_thinking_is_disabled_for_structured_and_auxiliary_calls(self) -> None:
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": "{\"ok\": true}"}}]}).encode("utf-8")

        def fake_urlopen(request, timeout=0):
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["url"] = request.full_url
            return FakeResponse()

        client = llm.OpenAICompatibleClient("https://api.deepseek.com/v1", "sk-test", "deepseek-flash", 30)
        with patch.object(llm.urllib.request, "urlopen", fake_urlopen):
            out = client.chat([{"role": "user", "content": "json"}], max_tokens=8192, temperature=0.0, response_format={"type": "json_object"})
        self.assertEqual(out, '{"ok": true}')
        self.assertEqual(captured["body"]["thinking"], {"type": "disabled"})
        self.assertEqual(captured["body"]["response_format"], {"type": "json_object"})
        self.assertEqual(captured["body"]["max_tokens"], 8192)
        self.assertTrue(captured["url"].endswith("/chat/completions"))
        # 非 DeepSeek 网关不强行发送 DeepSeek 专属 thinking 字段
        with patch.object(llm.urllib.request, "urlopen", fake_urlopen):
            llm.OpenAICompatibleClient("https://api.openai.com/v1", "sk-test", "gpt-4o-mini", 30).chat([{"role": "user", "content": "hi"}])
        self.assertNotIn("thinking", captured["body"])


class ChatLlmIntegrationTests(IsolatedSettingsMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._isolate_model_settings("integration")
        self.fake = FakeModelServer()
        self.db_path = DATA_DIR / "_test_llm_chat.db"
        _remove_sqlite(self.db_path)
        self.db = Database(self.db_path)
        reset_demo(self.db)

    def tearDown(self) -> None:
        self.fake.close()
        _remove_sqlite(self.db_path)
        shutil.rmtree(local_service.uploads_dir(self.db), ignore_errors=True)
        self._restore_model_settings()

    def _activate(self) -> None:
        model_config.save_settings({"base_url": self.fake.base_url, "model": "fake-chat", "api_key": "sk-fake-secret", "temperature": 0.3, "timeout": 20, "enabled": True})

    def test_greeting_and_general_question_use_llm_but_keep_tool_facts_and_drop_wrong_action(self) -> None:
        self._activate()
        self.fake.httpd.replies = ["你好呀，这是更自然的问候。", "滑坡是斜坡上的岩土体在重力作用下整体下滑的现象。"]
        first = chat.send_message(self.db, None, "你好")
        msg = first["conversation"]["messages"][-1]
        self.assertEqual(msg["meta"]["engine"], "llm")
        self.assertEqual(msg["meta"]["model"], "fake-chat")
        self.assertEqual(msg["content"], "你好呀，这是更自然的问候。")
        self.assertEqual(msg["meta"]["intent"], "greeting")
        cid = first["conversation"]["id"]
        second = chat.send_message(self.db, cid, "什么是滑坡？")
        reply = second["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["intent"], "fallback")
        self.assertEqual(reply["meta"]["engine"], "llm")
        self.assertEqual(reply["content"], "滑坡是斜坡上的岩土体在重力作用下整体下滑的现象。")
        self.assertNotIn("action", reply["meta"])
        # 发给模型的上下文包含本地事实草稿，且历史消息按 user/assistant 角色传入
        req = self.fake.requests[-1]
        roles = [m["role"] for m in req["body"]["messages"]]
        self.assertEqual(roles[0], "system")
        self.assertIn("assistant", roles)
        self.assertIn("verified_draft", req["body"]["messages"][-1]["content"])
        # 项目约束：数值、等级、工具执行结果仍来自确定性本地草稿
        self._activate()
        self.fake.httpd.replies = ["这是大模型润色后的趋势解释。", "这是大模型润色后的趋势解释。"]
        trend = chat.send_message(self.db, None, "今天的数据有什么变化？")
        last = trend["conversation"]["messages"][-1]
        self.assertEqual(last["meta"]["engine"], "llm")
        self.assertEqual(last["meta"]["action"]["type"], "navigate")
        context = self.fake.requests[-1]["body"]["messages"][-1]["content"]
        self.assertIn("49.0 mm", context)
        self.assertIn("GNSS-01", context)
        self.assertNotIn("sk-fake-secret", json.dumps(trend["conversation"], ensure_ascii=False))

    def test_model_failure_falls_back_to_verified_local_answer_and_records_reason(self) -> None:
        self._activate()
        self.fake.httpd.error_code = 401
        result = chat.send_message(self.db, None, "今天的数据有什么变化？")
        reply = result["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["intent"], "trend")
        self.assertEqual(reply["meta"]["engine"], "local_fallback")
        self.assertIn("49.0 mm", reply["content"])
        self.assertIn("GNSS-01", reply["content"])
        self.assertIn("401", reply["meta"]["fallback_reason"])
        self.assertNotIn("sk-fake-secret", json.dumps(result, ensure_ascii=False))
        stored = chat.get_conversation(self.db, result["conversation"]["id"])["messages"][-1]
        self.assertEqual(stored["meta"]["engine"], "local_fallback")

    def test_llm_receives_ocr_text_for_attachment_but_never_the_image_bytes(self) -> None:
        self._activate()
        self.fake.httpd.replies = ["我看了本机 OCR 的文字，草稿里 GNSS-07 累计位移为 36.8 mm；请核对原图后保存。"]
        img = make_test_screenshot()
        result = chat.send_message(self.db, None, "帮我分析这张截图", {"filename": "侧栏截图.png", "data_url": data_url_for(img)})
        reply = result["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["engine"], "llm")
        self.assertEqual(reply["meta"]["intent"], "image_analysis")
        self.assertEqual(reply["meta"]["action"]["type"], "open_local")
        req = self.fake.requests[-1]
        serialized = json.dumps(req["body"], ensure_ascii=False)
        self.assertIn("GNSS-07", serialized)
        self.assertIn("36.8", serialized)
        self.assertIn("本机", serialized)
        self.assertNotIn("data:image", serialized)
        self.assertNotIn("base64", serialized)
        for m in req["body"]["messages"]:
            self.assertIsInstance(m["content"], str)
        self.assertNotIn("sk-fake-secret", serialized)
        # 原图仍然只在本地 OCR，并且生成了可核对草稿
        aid = reply["meta"]["action"]["id"]
        self.assertEqual(local_service.get_local_analysis(self.db, aid)["status"], "needs_review")


class ModelSettingsApiTests(IsolatedSettingsMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._isolate_model_settings("api")
        self.fake = FakeModelServer()
        self.db_path = DATA_DIR / "_test_llm_api.db"
        _remove_sqlite(self.db_path)
        self.db = Database(self.db_path)
        reset_demo(self.db)
        self.server = make_server("127.0.0.1", 0, self.db)
        self.server.RequestHandlerClass.log_message = lambda *args, **kwargs: None
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.fake.close()
        _remove_sqlite(self.db_path)
        self._restore_model_settings()

    def request(self, path: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict, str]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw), raw
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, json.loads(raw), raw

    def test_status_save_test_chat_disable_and_clear_without_leaking_key(self) -> None:
        status, initial, _ = self.request("/api/chat/model/status")
        self.assertEqual(status, 200)
        self.assertFalse(initial["status"]["active"])
        status, bad, _ = self.request("/api/chat/model/save", "POST", {"base_url": "https://api.example.invalid/v1", "model": "fake-chat", "api_key": "", "enabled": True})
        self.assertEqual(status, 400)
        self.assertIn("API Key", bad["error"])
        payload = {"base_url": self.fake.base_url, "model": "fake-chat", "api_key": "sk-api-secret", "timeout": 20, "temperature": 0.3, "enabled": True}
        status, saved, raw = self.request("/api/chat/model/save", "POST", payload)
        self.assertEqual(status, 200)
        self.assertTrue(saved["status"]["active"])
        self.assertTrue(saved["status"]["has_api_key"])
        self.assertNotIn("sk-api-secret", raw)
        self.fake.httpd.replies = ["连接成功"]
        status, tested, raw_test = self.request("/api/chat/model/test", "POST", {})
        self.assertEqual(status, 200)
        self.assertTrue(tested["ok"])
        self.assertEqual(tested["reply"], "连接成功")
        self.assertNotIn("sk-api-secret", raw_test)
        self.fake.httpd.replies = ["大模型统一回复", "大模型统一回复"]
        status, chatted, raw_chat = self.request("/api/chat", "POST", {"message": "你好"})
        self.assertEqual(status, 200)
        reply = chatted["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["engine"], "llm")
        self.assertEqual(reply["content"], "大模型统一回复")
        self.assertEqual(reply["meta"]["model"], "fake-chat")
        self.assertNotIn("sk-api-secret", raw_chat)
        status, hist, raw_hist = self.request("/api/chat/conversations")
        self.assertEqual(len(hist["items"]), 1)
        self.assertNotIn("sk-api-secret", raw_hist)
        # 禁用但仍保留配置和密钥；再次留空保存应复用同一地址的密钥
        status, disabled, raw_disabled = self.request("/api/chat/model/save", "POST", {**payload, "api_key": "", "enabled": False})
        self.assertEqual(status, 200)
        self.assertTrue(disabled["status"]["configured"])
        self.assertFalse(disabled["status"]["active"])
        self.assertNotIn("sk-api-secret", raw_disabled)
        status, cleared, raw_cleared = self.request("/api/chat/model/clear", "POST", {})
        self.assertEqual(status, 200)
        self.assertFalse(cleared["status"]["configured"])
        self.assertNotIn("sk-api-secret", raw_cleared)


if __name__ == "__main__":
    unittest.main(verbosity=2)
