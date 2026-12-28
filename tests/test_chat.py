from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import chat, config, local_service, model_config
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


class ChatEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_settings_file = model_config.SETTINGS_FILE
        self._orig_provider = config.PROVIDER
        config.PROVIDER = "offline"
        self._env = {k: os.environ.pop(k, None) for k in _LLM_ENV_KEYS}
        model_config.SETTINGS_FILE = DATA_DIR / "_test_chat_model.json"
        _remove_sqlite(model_config.SETTINGS_FILE)
        self.db_path = DATA_DIR / "_test_chat.db"
        _remove_sqlite(self.db_path)
        self.db = Database(self.db_path)
        reset_demo(self.db)

    def tearDown(self) -> None:
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        model_config.SETTINGS_FILE = self._orig_settings_file
        config.PROVIDER = self._orig_provider
        for k, v in self._env.items():
            if v is not None:
                os.environ[k] = v
        _remove_sqlite(self.db_path)
        shutil.rmtree(local_service.uploads_dir(self.db), ignore_errors=True)

    def test_plain_questions_route_to_helpful_intents(self) -> None:
        cases = [
            ("你好", "greeting", "边坡智析 AI 助手"),
            ("你能做什么？", "capability", "看懂截图"),
            ("当前预警标准是什么？", "threshold", "40.0"),
            ("今天的数据有什么变化？", "trend", "49.0"),
            ("我的截图数据怎么样？", "data_summary", "110"),
            ("为什么会有误报？", "optimization", "v2"),
            ("这是个完全无关的问题吗", "fallback", "暂时没有把握"),
        ]
        for message, intent, needle in cases:
            with self.subTest(message=message):
                res = chat.send_message(self.db, None, message)
                msg = res["conversation"]["messages"][-1]
                self.assertEqual(msg["role"], "assistant")
                self.assertEqual(msg["meta"]["intent"], intent)
                self.assertIn(needle, msg["content"])
                self.assertIsInstance(msg["meta"].get("suggestions", []), list)
        self.assertEqual(len(chat.list_conversations(self.db)), len(cases))
        first = chat.list_conversations(self.db)[-1]
        self.assertEqual(first["title"], "你好")

    def test_risk_chat_really_runs_agent_and_continues_same_conversation(self) -> None:
        first = chat.send_message(self.db, None, "现在有没有风险？")
        conv = first["conversation"]
        reply = conv["messages"][-1]
        self.assertEqual(reply["meta"]["intent"], "risk_assessment")
        action = reply["meta"]["action"]
        self.assertEqual(action["type"], "open_run")
        self.assertIsInstance(action["id"], int)
        self.assertIn("橙色预警", reply["content"])
        self.assertIn("建议这样处理", reply["content"])
        self.assertIn("不会自己发通知", reply["content"])
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM agent_runs WHERE kind='risk_assessment'"), 1)
        # 同一 conversation_id 继续追问，消息累加而不是新建会话
        second = chat.send_message(self.db, conv["id"], "为什么会有误报？")
        self.assertEqual(second["conversation"]["id"], conv["id"])
        self.assertEqual(len(second["conversation"]["messages"]), 4)
        self.assertEqual([m["role"] for m in second["conversation"]["messages"]], ["user", "assistant", "user", "assistant"])
        self.assertEqual(second["conversation"]["messages"][-1]["meta"]["intent"], "optimization")
        self.assertEqual(len(chat.list_conversations(self.db)), 1)

    def test_chat_accepts_new_screenshot_as_attachment_and_links_review_draft(self) -> None:
        img = make_test_screenshot()
        attachment = {"filename": "对话里上传的日报.png", "data_url": data_url_for(img)}
        res = chat.send_message(self.db, None, "帮我看看这张截图", attachment)
        conv = res["conversation"]
        user_msg, assistant_msg = conv["messages"]
        self.assertEqual(user_msg["content"], "帮我看看这张截图")
        self.assertEqual(user_msg["meta"]["attachment"]["filename"], "对话里上传的日报.png")
        self.assertTrue(user_msg["meta"]["attachment"]["image_url"].startswith("/api/local/images/"))
        self.assertEqual(assistant_msg["meta"]["intent"], "image_analysis")
        self.assertEqual(assistant_msg["meta"]["action"]["type"], "open_local")
        self.assertIn("没有上传云端", assistant_msg["content"])
        self.assertIn("GNSS-07", assistant_msg["content"])
        self.assertIn("36.8 mm", assistant_msg["content"])
        aid = assistant_msg["meta"]["action"]["id"]
        row = local_service.get_local_analysis(self.db, aid)
        self.assertEqual(row["status"], "needs_review")
        self.assertEqual(len(row["draft_records"]), 2)
        # 确认后，聊天中引用的同一张本地识图结果变为已保存
        saved = local_service.confirm_analysis(self.db, aid, row["draft_records"])
        self.assertEqual(saved["status"], "confirmed")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='local_image_ocr'"), 2)
        # 新开一段无文字纯图片消息
        only_image = chat.send_message(self.db, None, "", {"filename": "只有图.png", "data_url": data_url_for(img)})
        self.assertEqual(only_image["conversation"]["messages"][0]["content"], "请帮我识别这张截图")
        self.assertTrue(only_image["conversation"]["title"].startswith("图片识别"))


class ChatApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_settings_file = model_config.SETTINGS_FILE
        self._orig_provider = config.PROVIDER
        config.PROVIDER = "offline"
        self._env = {k: os.environ.pop(k, None) for k in _LLM_ENV_KEYS}
        model_config.SETTINGS_FILE = DATA_DIR / "_test_chat_api_model.json"
        _remove_sqlite(model_config.SETTINGS_FILE)
        self.db_path = DATA_DIR / "_test_chat_api.db"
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
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        model_config.SETTINGS_FILE = self._orig_settings_file
        config.PROVIDER = self._orig_provider
        for k, v in self._env.items():
            if v is not None:
                os.environ[k] = v
        _remove_sqlite(self.db_path)
        shutil.rmtree(local_service.uploads_dir(self.db), ignore_errors=True)

    def request(self, path: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_chat_api_greeting_new_conversation_history_and_errors(self) -> None:
        status, empty = self.request("/api/chat/conversations")
        self.assertEqual(status, 200)
        self.assertEqual(empty["items"], [])
        status, created = self.request("/api/chat", "POST", {"message": "你好"})
        self.assertEqual(status, 200)
        self.assertTrue(created["created"])
        conv = created["conversation"]
        self.assertEqual(len(conv["messages"]), 2)
        self.assertEqual(conv["messages"][-1]["meta"]["intent"], "greeting")
        status, replied = self.request("/api/chat", "POST", {"conversation_id": conv["id"], "message": "今天的数据有什么变化？"})
        self.assertEqual(status, 200)
        self.assertFalse(replied["created"])
        self.assertEqual(len(replied["conversation"]["messages"]), 4)
        status, hist = self.request("/api/chat/conversations")
        self.assertEqual(len(hist["items"]), 1)
        self.assertEqual(hist["items"][0]["title"], "你好")
        status, loaded = self.request(f"/api/chat/conversations/{conv['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(len(loaded["conversation"]["messages"]), 4)
        status, bad = self.request("/api/chat", "POST", {"message": "   "})
        self.assertEqual(status, 400)
        self.assertIn("请输入", bad["error"])
        status, missing = self.request("/api/chat", "POST", {"conversation_id": 99999, "message": "你好"})
        self.assertEqual(status, 404)
        # 重置后聊天记录清空
        status, reset = self.request("/api/demo/reset", "POST", {})
        self.assertEqual(status, 200)
        status, hist2 = self.request("/api/chat/conversations")
        self.assertEqual(hist2["items"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
