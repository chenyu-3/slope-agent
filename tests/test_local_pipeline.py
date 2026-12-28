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

from app import agent, chat, config, local_service, model_config
from app.db import Database
from app.seed import reset_demo
from app.server import make_server
from app.store import get_active_rule, get_local_snapshots
from tests.test_local_vision import data_url_for, make_test_screenshot

DATA_DIR = ROOT / "data"
_LLM_ENV_KEYS = ("SLOPE_AGENT_LLM_BASE_URL", "SLOPE_AGENT_LLM_API_KEY", "SLOPE_AGENT_LLM_MODEL", "SLOPE_AGENT_LLM_ENABLED", "SLOPE_AGENT_LLM_TIMEOUT", "SLOPE_AGENT_LLM_TEMPERATURE")


def _remove_sqlite(path: Path) -> None:
    for candidate in (path, Path(str(path) + "-journal"), Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


class LocalOcrPipelineTests(unittest.TestCase):
    """从空白项目开始：确认识图读数 → 趋势 → 风险研判 → 工单 → 反馈。"""

    def setUp(self) -> None:
        self._orig_settings_file = model_config.SETTINGS_FILE
        self._orig_provider = config.PROVIDER
        self._env_backup = {k: os.environ.pop(k, None) for k in _LLM_ENV_KEYS}
        config.PROVIDER = "offline"
        model_config.SETTINGS_FILE = DATA_DIR / "_test_local_pipeline_model_none.json"
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        self.db_path = DATA_DIR / "_test_local_pipeline.db"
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

    def _confirm_reading(self, value: float, observed_at: str, point_id: str = "PIPE-01", point_name: str = "东帮 PIPE-01") -> dict:
        a = local_service.analyze_upload(self.db, f"{point_id}.png", data_url_for(make_test_screenshot()))
        records = [r for r in a["draft_records"] if r["metric"] == "cumulative_displacement_mm"]
        self.assertEqual(len(records), 1)
        rec = records[0]
        rec.update({"point_id": point_id, "point_name": point_name, "value": value, "observed_at": observed_at})
        return local_service.confirm_analysis(self.db, a["id"], [rec])

    def test_single_reading_can_run_risk_threshold_but_does_not_invent_trend_rate(self) -> None:
        self._confirm_reading(15.0, "2026-12-24T10:30:00+08:00")
        rules = get_active_rule(self.db)
        snaps = get_local_snapshots(self.db, rules)
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["n"], 1)
        self.assertIsNone(snaps[0]["last_delta"])
        self.assertIsNone(snaps[0]["last_rate"])
        status, a = self.get("/api/analytics")
        self.assertEqual(status, 200)
        self.assertEqual(a["data_mode"], "local_ocr")
        self.assertEqual(a["selected_point_id"], "PIPE-01")
        self.assertEqual(a["selected"]["latest_value"], 15.0)
        self.assertEqual(a["dates"], ["2026-12-24T10:30:00+08:00"])
        self.assertEqual(len(a["all_snapshots"]), 1)
        # 可由真实认知读数运行风险分析；单次未达预警线 → monitoring，不编造速度
        run = agent.run_assessment(self.db)
        self.assertEqual(run["result"]["source_kind"], "local_image_ocr")
        self.assertEqual(run["risk_level"], "none")
        self.assertEqual(run["status"], "monitoring")
        self.assertEqual(run["result"]["zone_result"]["zone"], "截图识图确认")
        self.assertIsNone(run["result"]["zone_result"]["points"][0]["last_rate"])
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM work_orders"), 0)

    def test_two_confirmed_readings_flow_through_trend_risk_work_order_and_feedback(self) -> None:
        self._confirm_reading(36.8, "2026-12-24T10:30:00+08:00")
        self._confirm_reading(42.0, "2026-12-25T10:30:00+08:00")
        status, cfg = self.get("/api/demo/config")
        self.assertEqual(cfg["data_mode"], "local_ocr")
        self.assertEqual(cfg["points"][0]["point_id"], "PIPE-01")
        self.assertEqual(cfg["dates"], ["2026-12-24T10:30:00+08:00", "2026-12-25T10:30:00+08:00"])
        self.assertEqual(cfg["zones"], ["截图识图确认"])
        status, a = self.get("/api/analytics")
        sel = a["selected"]
        self.assertEqual(sel["n"], 2)
        self.assertAlmostEqual(sel["latest_value"], 42.0)
        self.assertAlmostEqual(sel["last_delta"], 5.2)
        self.assertAlmostEqual(sel["last_rate"], 5.2)
        self.assertEqual(sel["quality_status"], "ok")
        pr = a["zone_results"]["截图识图确认"]["points"][0]
        self.assertEqual(pr["level"], "orange")  # 42 >= 橙色累计阈值40；5.2>=蓝色速率线4，取高
        self.assertEqual(pr["raw_level"], "orange")
        # 选定较早时刻：只看到第一天 1 次读数
        status, earlier = self.get("/api/analytics?point_id=PIPE-01&as_of=2026-12-24T10:30:00%2B08:00")
        self.assertEqual(status, 200)
        self.assertEqual(earlier["selected"]["n"], 1)
        self.assertAlmostEqual(earlier["selected"]["latest_value"], 36.8)
        # 运行真实风险研判（不带任何预置/仿真参数）
        status, run_resp = self.post("/api/runs", {"as_of": "2026-12-25T10:30:00+08:00", "zone": "截图识图确认"})
        self.assertEqual(status, 200)
        run = run_resp["run"]
        self.assertEqual(run["risk_level"], "orange")
        self.assertEqual(run["status"], "awaiting_approval")
        self.assertEqual(run["result"]["source_kind"], "local_image_ocr")
        self.assertIn("上传并人工确认", run["result"]["summary"])
        self.assertIn("42.0", run["result"]["summary"])
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM agent_runs WHERE kind='risk_assessment'"), 1)
        # 人工批准 → 模拟工单
        status, approved = self.post(f"/api/runs/{run['id']}/approve-execute", {"actor": "值班负责人"})
        self.assertEqual(status, 200)
        wo = approved["work_order"]
        self.assertEqual(wo["risk_level"], "orange")
        self.assertEqual(wo["status"], "awaiting_feedback")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM work_orders"), 1)
        # 反馈误报：本地数据无固定回放基准，不自动生成虚假的优化提案；反馈与工单关闭正常记录
        status, fb = self.post(f"/api/work-orders/{wo['id']}/feedback", {"outcome": "false_positive", "cause": "识别或读数可能有误，需要复核", "comment": "本地数据无固定回放集"})
        self.assertEqual(status, 200)
        self.assertEqual(fb["feedback"]["outcome"], "false_positive")
        self.assertIsNone(fb["proposal"])
        self.assertIn("不会自动生成规则改进提案", fb["proposal_message"])
        self.assertEqual(fb["work_order"]["status"], "closed")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM rule_proposals"), 0)
        status, dash = self.get("/api/dashboard")
        self.assertEqual(dash["stats"]["work_orders"], 1)
        self.assertEqual(dash["stats"]["risk_runs"], 1)

    def test_chat_trend_and_risk_use_confirmed_ocr_readings_instead_of_no_data(self) -> None:
        self._confirm_reading(20.0, "2026-12-24T10:30:00+08:00")
        self._confirm_reading(33.0, "2026-12-25T10:30:00+08:00")
        res = chat.send_message(self.db, None, "今天的数据有什么变化？")
        reply = res["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["intent"], "trend")
        self.assertIn("人工确认的截图读数", reply["content"])
        self.assertIn("PIPE-01", reply["content"])
        self.assertIn("33", reply["content"])
        self.assertIn("13.00 mm/天", reply["content"])  # 日变化 = (33-20)/1天
        conv_id = res["conversation"]["id"]
        risk = chat.send_message(self.db, conv_id, "帮我分析一下现在有没有风险")
        reply = risk["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["intent"], "risk_assessment")
        self.assertEqual(reply["meta"]["action"]["type"], "open_run")
        self.assertIn("人工确认", reply["content"])
        run = agent.get_run(self.db, reply["meta"]["run_id"])
        self.assertEqual(run["risk_level"], "orange")  # 累计33达到黄色线，但日变化13达到橙色速率线13.0，取较高等级
        self.assertEqual(run["result"]["source_kind"], "local_image_ocr")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM agent_runs WHERE kind='risk_assessment'"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
