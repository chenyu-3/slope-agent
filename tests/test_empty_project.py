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

from app import config, local_service, model_config
from app.db import Database
from app.seed import reset_demo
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


class EmptyProjectTests(unittest.TestCase):
    """项目必须从空白开始；旧的演示夹具只在其他测试显式调用 support.py 时使用。"""

    def setUp(self) -> None:
        self._orig_settings_file = model_config.SETTINGS_FILE
        self._orig_provider = config.PROVIDER
        self._env_backup = {k: os.environ.pop(k, None) for k in _LLM_ENV_KEYS}
        config.PROVIDER = "offline"
        model_config.SETTINGS_FILE = DATA_DIR / "_test_empty_model.json"
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        self.db_path = DATA_DIR / "_test_empty_project.db"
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
        _remove_sqlite(self.db_path)
        shutil.rmtree(local_service.uploads_dir(self.db), ignore_errors=True)
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        model_config.SETTINGS_FILE = self._orig_settings_file
        config.PROVIDER = self._orig_provider
        for k in _LLM_ENV_KEYS:
            os.environ.pop(k, None)
        for k, v in self._env_backup.items():
            if v is not None:
                os.environ[k] = v

    def get(self, path: str) -> tuple[int, dict]:
        try:
            with urllib.request.urlopen(self.base + path, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode("utf-8"), method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_fresh_project_has_no_preset_evidence_observations_or_runs(self) -> None:
        for table in ("evidence", "observations", "points", "agent_runs", "work_orders", "rule_proposals", "feedback", "live_analyses", "chat_conversations", "chat_messages"):
            self.assertEqual(self.db.scalar(f"SELECT COUNT(*) FROM {table}"), 0, table)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM rule_versions"), 1)  # 只有默认规则配置
        status, dash = self.get("/api/dashboard")
        self.assertEqual(status, 200)
        stats = dash["stats"]
        self.assertEqual(stats["evidence_total"], 0)
        self.assertEqual(stats["evidence_analyzed"], 0)
        self.assertEqual(stats["observation_total"], 0)
        self.assertEqual(stats["screenshot_observations"], 0)
        self.assertEqual(stats["simulated_observations"], 0)
        self.assertEqual(stats["local_image_records"], 0)
        self.assertEqual(stats["risk_runs"], 0)
        self.assertEqual(dash["evidence"], [])
        self.assertEqual(dash["active_rule"]["version"], "v1")
        status, evidence = self.get("/api/evidence")
        self.assertEqual(status, 200)
        self.assertEqual(evidence["items"], [])
        status, cfg = self.get("/api/demo/config")
        self.assertEqual(status, 200)
        self.assertEqual(cfg["points"], [])
        self.assertEqual(cfg["dates"], [])
        self.assertEqual(cfg["zones"], [])
        self.assertIsNone(cfg["final_as_of"])
        status, obs = self.get("/api/observations")
        self.assertEqual(status, 200)
        self.assertEqual(obs["total"], 0)
        self.assertEqual(obs["items"], [])

    def test_empty_states_do_not_fabricate_trends_or_risk_and_no_model_call(self) -> None:
        status, analytics = self.get("/api/analytics")
        self.assertEqual(status, 200)
        self.assertTrue(analytics["empty"])
        self.assertIsNone(analytics["selected"])
        self.assertEqual(analytics["point_options"], [])
        self.assertEqual(analytics["dates"], [])
        status, run_resp = self.post("/api/runs", {})
        self.assertEqual(status, 400)
        self.assertIn("没有可用于风险研判", run_resp["error"])
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM agent_runs"), 0)
        # 对话中的趋势/风险问题必须诚实返回无数据，不生成伪曲线或伪结论
        status, trend = self.post("/api/chat", {"message": "今天的数据有什么变化？"})
        self.assertEqual(status, 200)
        meta = trend["conversation"]["messages"][-1]["meta"]
        content = trend["conversation"]["messages"][-1]["content"]
        self.assertEqual(meta["intent"], "trend_no_data")
        self.assertEqual(meta["engine"], "local_rule")
        self.assertIn("还没有已确认的累计位移读数", content)
        self.assertNotIn("49.0", content)
        status, risk = self.post("/api/chat", {"message": "帮我分析一下现在有没有风险"})
        self.assertEqual(status, 200)
        meta = risk["conversation"]["messages"][-1]["meta"]
        content = risk["conversation"]["messages"][-1]["content"]
        self.assertEqual(meta["intent"], "risk_no_data")
        self.assertIn("不会给出风险或预警结论", content)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM agent_runs"), 0)
        status, data = self.post("/api/chat", {"message": "现在有多少条数据？"})
        reply = data["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["intent"], "data_summary")
        self.assertIn("还没有任何观测数据", reply["content"])
        self.assertNotIn("4 张示例截图", reply["content"])

    def test_upload_and_confirm_creates_the_first_real_data_from_empty_start(self) -> None:
        analysis = local_service.analyze_upload(self.db, "第一张截图.png", data_url_for(make_test_screenshot()))
        self.assertEqual(analysis["status"], "needs_review")
        self.assertEqual(len(analysis["draft_records"]), 2)
        saved = local_service.confirm_analysis(self.db, analysis["id"], analysis["draft_records"])
        self.assertEqual(saved["status"], "confirmed")
        status, dash = self.get("/api/dashboard")
        stats = dash["stats"]
        self.assertEqual(stats["evidence_total"], 0)
        self.assertEqual(stats["screenshot_observations"], 0)
        self.assertEqual(stats["simulated_observations"], 0)
        self.assertEqual(stats["local_image_records"], 2)
        self.assertEqual(stats["observation_total"], 2)
        status, obs = self.get("/api/observations?source_kind=local_image_ocr")
        self.assertEqual(obs["total"], 2)
        self.assertEqual({x["point_id"] for x in obs["items"]}, {"GNSS-07"})
        self.assertTrue(all(x["source_label"] == "识图确认" for x in obs["items"]))
        # 清空后重新为空
        result = reset_demo(self.db)
        self.assertEqual(result["evidence"], 0)
        self.assertEqual(result["observations"], 0)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM live_analyses"), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
