from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import agent, analytics, config, llm, optimizer, perception
from app import rules as rule_engine
from app.db import Database
from app.domain import BENCHMARK_SCENARIOS, FINAL_AS_OF, SPIKE_AS_OF
from tests.support import reset_demo_fixture as reset_demo
from app.server import make_server
from app.store import get_active_rule, get_snapshots


DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)


def _remove_sqlite(path: Path) -> None:
    for candidate in (path, Path(str(path) + "-journal"), Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


class AgentCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db_path = DATA_DIR / "_test_core.db"
        _remove_sqlite(self.db_path)
        self.db = Database(self.db_path)
        self.reset = reset_demo(self.db)

    def tearDown(self) -> None:
        _remove_sqlite(self.db_path)

    def test_seeded_public_interfaces_are_analyzed_and_traceable(self) -> None:
        self.assertEqual(self.reset["evidence"], 4)
        evidence = self.db.query("SELECT * FROM evidence ORDER BY id")
        self.assertEqual({e["id"] for e in evidence}, {"fig08", "fig09", "fig12", "fig13"})
        for item in evidence:
            self.assertEqual(item["status"], "analyzed")
            self.assertEqual(item["analysis_mode"], "offline_replay")
            analysis = json.loads(item["analysis_json"])
            self.assertTrue(analysis["function_summary"])
            self.assertGreaterEqual(len(analysis["datasets"]), 1)
            self.assertTrue(analysis["_meta"]["license"].startswith("CC BY-NC-ND"))
            self.assertEqual(len(item["sha256"]), 64)
        count_runs = self.db.scalar("SELECT COUNT(*) FROM agent_runs WHERE kind='interface_analysis'")
        self.assertEqual(count_runs, 4)

    def test_screenshot_extraction_is_normalized_without_inventing_units(self) -> None:
        rows = self.db.query("SELECT * FROM observations WHERE source_kind='screenshot_extraction'")
        self.assertEqual(len(rows), 15)  # 5 条测点记录 × X/Y/Z
        self.assertEqual({r["metric"] for r in rows}, {"raw_monitor_x", "raw_monitor_y", "raw_monitor_z"})
        self.assertTrue(all(r["unit"] is None for r in rows))
        self.assertTrue(all(r["quality_flag"] == "unit_missing" for r in rows))
        first = self.db.one(
            "SELECT * FROM observations WHERE evidence_id='fig09' AND point_id='65232501969202GN0015' AND observed_at='2025-08-01T15:00:00' ORDER BY metric"
        )
        self.assertIsNotNone(first)
        fig09 = json.loads(self.db.one("SELECT analysis_json FROM evidence WHERE id='fig09'")["analysis_json"])
        self.assertEqual(len(fig09["extracted_records"]), 5)
        self.assertEqual(fig09["extracted_records"][0]["x"], 0.8)
        self.assertTrue(any("单位" in item for item in fig09["limitations"]))

    def test_total_observations_and_source_separation(self) -> None:
        counts = {r["source_kind"]: r["n"] for r in self.db.query("SELECT source_kind, COUNT(*) n FROM observations GROUP BY source_kind")}
        self.assertEqual(counts, {"screenshot_extraction": 15, "simulated_replay": 95})
        snapshots = get_snapshots(self.db, FINAL_AS_OF, get_active_rule(self.db))
        self.assertEqual(len(snapshots), 5)
        self.assertEqual({s["zone"] for s in snapshots}, {"东帮示范坡面", "北帮稳定基准区"})

    def test_v1_real_multi_source_anomaly_is_orange_with_evidence(self) -> None:
        run = agent.run_assessment(self.db, as_of=FINAL_AS_OF)
        self.assertEqual(run["risk_level"], "orange")
        self.assertEqual(run["status"], "awaiting_approval")
        result = run["result"]
        self.assertEqual(result["rule_version"], "v1")
        self.assertIn("橙色预警", result["summary"])
        points = {p["point_id"]: p for p in result["zone_result"]["points"]}
        self.assertEqual(points["GNSS-01"]["level"], "orange")
        self.assertEqual(points["INC-01"]["level"], "yellow")
        self.assertEqual(points["GNSS-03"]["level"], "none")
        self.assertEqual(points["GNSS-01"]["latest_value"], 49.0)
        self.assertEqual(points["GNSS-01"]["last_rate"], 7.0)
        trigger = points["GNSS-01"]["triggers"][0]
        self.assertEqual(trigger["metric"], "cumulative_displacement_mm")
        self.assertEqual(trigger["threshold"], 40.0)
        self.assertEqual(points["GNSS-01"]["corroborated_by"], [])  # v1 尚未启用多源印证门槛
        self.assertIn("INC-01", result["summary"])
        self.assertEqual([s["phase"] for s in run["trace"]], ["感知", "分析", "分析", "决策"])
        self.assertEqual(result["comparison"]["control_zone"], "北帮稳定基准区")
        self.assertGreater(result["comparison"]["rate_difference"], 3.0)

    def test_v1_single_point_spike_is_false_positive_and_keeps_quality_warning(self) -> None:
        run = agent.run_assessment(self.db, as_of=SPIKE_AS_OF)
        self.assertEqual(run["risk_level"], "yellow")
        self.assertEqual(run["status"], "awaiting_approval")
        points = {p["point_id"]: p for p in run["result"]["zone_result"]["points"]}
        spike = points["GNSS-03"]
        self.assertEqual(spike["raw_level"], "yellow")
        self.assertEqual(spike["level"], "yellow")
        self.assertEqual(spike["last_rate"], 11.4)
        self.assertEqual(spike["quality_status"], "suspect_jump")
        self.assertEqual(run["result"]["data_quality_issues"][0]["type"], "single_point_jump")
        self.assertIn("读数检查还发现一个疑点", run["result"]["summary"])
        self.assertIn("建议先检查设备", run["result"]["summary"])
        # 同一时刻的深部、邻点、对照区都未触发
        self.assertEqual(points["GNSS-01"]["level"], "none")
        self.assertEqual(points["INC-01"]["level"], "none")

    def test_stable_control_zone_produces_no_alert(self) -> None:
        run = agent.run_assessment(self.db, as_of=FINAL_AS_OF, zone="北帮稳定基准区")
        self.assertEqual(run["risk_level"], "none")
        self.assertEqual(run["status"], "monitoring")
        self.assertFalse(run["result"]["data_quality_issues"])
        self.assertTrue(all(p["level"] == "none" for p in run["result"]["zone_result"]["points"]))

    def test_huawei_mode_without_credentials_falls_back_safely(self) -> None:
        old_provider = config.PROVIDER
        old_key = config.HUAWEI_MAAS_API_KEY
        try:
            config.PROVIDER = "huawei_maas"
            config.HUAWEI_MAAS_API_KEY = ""
            result = perception.analyze_evidence(self.db, "fig09")
            meta = result["analysis"]["_meta"]
            self.assertEqual(meta["analysis_mode"], "offline_replay_fallback")
            self.assertIn("配置不完整", meta["fallback_reason"])
            self.assertEqual(result["inserted"], 15)
            run = agent.run_assessment(self.db, as_of=FINAL_AS_OF)
            self.assertEqual(run["risk_level"], "orange")  # 失败回退不改变确定性预警结论
            self.assertIn("回退", run["result"]["explanation_source"])
            self.assertTrue(run["result"]["ai_error"])
        finally:
            config.PROVIDER = old_provider
            config.HUAWEI_MAAS_API_KEY = old_key

    def test_llm_json_parser_accepts_fenced_and_wrapped_json(self) -> None:
        self.assertEqual(llm._extract_json('```json\n{"screen_type": "x", "datasets": []}\n```'), {"screen_type": "x", "datasets": []})
        self.assertEqual(llm._extract_json('result: {"a": 1} end'), {"a": 1})
        with self.assertRaises(llm.ModelError):
            llm._extract_json("not json at all")

    def test_approval_creates_simulated_work_order_and_is_idempotent(self) -> None:
        run = agent.run_assessment(self.db, as_of=FINAL_AS_OF)
        wo = agent.approve_and_execute(self.db, run["id"])
        self.assertTrue(wo["code"].startswith("WO-"))
        self.assertEqual(wo["status"], "awaiting_feedback")
        self.assertEqual(len(wo["actions"]), 3)
        self.assertTrue(all(a["simulated"] for a in wo["actions"]))
        second = agent.approve_and_execute(self.db, run["id"])
        self.assertEqual(second["id"], wo["id"])
        updated = agent.get_run(self.db, run["id"])
        self.assertEqual(updated["status"], "awaiting_feedback")
        self.assertEqual(updated["trace"][-1]["phase"], "执行")
        self.assertEqual(updated["trace"][-1]["tool"], "approve_and_dispatch")

    def test_feedback_false_positive_creates_evaluated_proposal_then_v2_prevents_recurrence(self) -> None:
        # 先记录一次真实异常的确认反馈：即使结果有效，也不应修改规则。
        true_run = agent.run_assessment(self.db, as_of=FINAL_AS_OF)
        true_wo = agent.approve_and_execute(self.db, true_run["id"])
        confirmed = agent.submit_feedback(self.db, true_wo["id"], "confirmed", cause="现场确认异常属实", comment="多源吻合")
        self.assertIsNone(confirmed["proposal"])
        self.assertEqual(confirmed["work_order"]["status"], "closed")
        self.assertEqual(agent.get_active_rule(self.db)["version"], "v1")

        # v1 对单点跳变发出黄色预警；人工标记误报。
        spike_run = agent.run_assessment(self.db, as_of=SPIKE_AS_OF)
        spike_wo = agent.approve_and_execute(self.db, spike_run["id"])
        feedback = agent.submit_feedback(
            self.db,
            spike_wo["id"],
            "false_positive",
            cause="单点瞬时跳变，疑似 GNSS 信号抖动",
            comment="复测恢复正常",
        )
        proposal = feedback["proposal"]
        self.assertIsNotNone(proposal)
        self.assertEqual(proposal["status"], "proposed")
        self.assertEqual(proposal["base_version"], "v1")
        self.assertEqual(proposal["candidate_version"], "v2")
        self.assertEqual(agent.get_active_rule(self.db)["version"], "v1")  # 未经审批不能自动生效
        self.assertEqual(proposal["rules"]["persistence"], {"enabled": True, "min_consecutive": 2})
        self.assertTrue(proposal["rules"]["corroboration"]["enabled"])
        self.assertEqual(len(proposal["changes"]), 2)

        baseline, candidate = proposal["metrics"]["baseline"], proposal["metrics"]["candidate"]
        self.assertEqual((baseline["tp"], baseline["fp"], baseline["tn"], baseline["fn"]), (1, 1, 1, 0))
        self.assertEqual((candidate["tp"], candidate["fp"], candidate["tn"], candidate["fn"]), (1, 0, 2, 0))
        self.assertEqual(baseline["precision"], 0.5)
        self.assertEqual(candidate["precision"], 1.0)
        self.assertEqual(candidate["recall"], 1.0)
        self.assertGreater(candidate["f1"], baseline["f1"])
        spike_detail = next(d for d in candidate["details"] if d["id"] == "single_sensor_spike")
        self.assertEqual(spike_detail["predicted_level"], "none")
        self.assertTrue(spike_detail["predicted_data_quality_issue"])
        true_detail = next(d for d in candidate["details"] if d["id"] == "multi_source_anomaly")
        self.assertEqual(true_detail["predicted_level"], "orange")
        self.assertTrue(true_detail["correct"])

        # 人工审批后才切换规则版本。
        approved = agent.approve_proposal(self.db, proposal["id"])
        self.assertEqual(approved["active_rule"]["version"], "v2")
        statuses = {v["version"]: v["status"] for v in agent.list_rule_versions(self.db)}
        self.assertEqual(statuses, {"v2": "active", "v1": "archived"})
        self.assertEqual(agent.get_proposal(self.db, proposal["id"])["status"], "approved")
        self.assertEqual(agent.get_run(self.db, spike_run["id"])["trace"][-1]["phase"], "优化")

        # 同一时刻的“单点跳变”不再误报，但仍保留数据质量疑点与复测建议。
        rerun_spike = agent.run_assessment(self.db, as_of=SPIKE_AS_OF)
        self.assertEqual(rerun_spike["risk_level"], "none")
        self.assertEqual(rerun_spike["status"], "data_quality_review")
        spike_points = {p["point_id"]: p for p in rerun_spike["result"]["zone_result"]["points"]}
        gnss03 = spike_points["GNSS-03"]
        self.assertEqual((gnss03["raw_level"], gnss03["level"]), ("yellow", "none"))
        self.assertEqual(gnss03["consecutive_counts"]["yellow"], 1)
        self.assertFalse(gnss03["persistence_passed"])
        self.assertEqual(len(rerun_spike["result"]["data_quality_issues"]), 1)
        self.assertTrue(any("检查" in r and "传感器" in r for r in rerun_spike["result"]["recommendations"]))

        # 真正的多源异常在 v2 下仍是橙色，且被深部测斜印证，没有因降误报而漏报。
        rerun_true = agent.run_assessment(self.db, as_of=FINAL_AS_OF)
        self.assertEqual(rerun_true["risk_level"], "orange")
        self.assertEqual(rerun_true["status"], "awaiting_approval")
        points = {p["point_id"]: p for p in rerun_true["result"]["zone_result"]["points"]}
        self.assertEqual(points["GNSS-01"]["level"], "orange")
        self.assertEqual(points["GNSS-01"]["corroborated_by"], ["INC-01"])
        self.assertEqual(points["GNSS-01"]["consecutive_counts"]["orange"], 2)
        self.assertEqual(points["INC-01"]["level"], "yellow")

    def test_rejecting_proposal_keeps_current_rule(self) -> None:
        run = agent.run_assessment(self.db, as_of=SPIKE_AS_OF)
        wo = agent.approve_and_execute(self.db, run["id"])
        fb = agent.submit_feedback(self.db, wo["id"], "sensor_fault", cause="供电异常导致单点数据跳变")
        prop = fb["proposal"]
        self.assertIsNotNone(prop)
        rejected = agent.reject_proposal(self.db, prop["id"])
        self.assertEqual(rejected["proposal"]["status"], "rejected")
        self.assertEqual(agent.get_active_rule(self.db)["version"], "v1")
        self.assertEqual(agent.list_rule_versions(self.db)[0]["version"], "v1")

    def test_reset_clears_runtime_business_state_only(self) -> None:
        run = agent.run_assessment(self.db, as_of=FINAL_AS_OF)
        agent.approve_and_execute(self.db, run["id"])
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM agent_runs WHERE kind='risk_assessment'"), 1)
        result = reset_demo(self.db)
        self.assertEqual(result["evidence"], 4)
        self.assertEqual(result["observations"], 110)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM work_orders"), 0)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM feedback"), 0)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM rule_proposals"), 0)
        self.assertEqual(agent.get_active_rule(self.db)["version"], "v1")


class ApiIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db_path = DATA_DIR / "_test_api.db"
        _remove_sqlite(self.db_path)
        self.db = Database(self.db_path)
        reset_demo(self.db)
        self.server = make_server("127.0.0.1", 0, self.db)
        self.server.RequestHandlerClass.log_message = lambda *args, **kwargs: None
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        _remove_sqlite(self.db_path)

    def request(self, path: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict | str]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, json.loads(raw) if "json" in ctype else raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            return exc.code, json.loads(raw)

    def test_static_pages_and_health(self) -> None:
        status, html = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn("边坡智析 Agent", html)
        status, js = self.request("/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn("runAgent", js)
        status, health = self.request("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["provider"]["id"], "offline")
        status, dashboard = self.request("/api/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(dashboard["stats"]["evidence_analyzed"], 4)
        self.assertEqual(dashboard["stats"]["observation_total"], 110)
        self.assertEqual(dashboard["active_rule"]["version"], "v1")

    def test_screenshot_evidence_is_served_without_login(self) -> None:
        with urllib.request.urlopen(self.base + "/evidence/paper_fig12_visualization.jpg", timeout=10) as resp:
            raw = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(raw[:2], b"\xff\xd8")
            # 测试夹具使用临时占位 JPEG，不再携带原论文截图
            self.assertGreater(len(raw), 1000)

    def test_api_observation_filters_and_analytics(self) -> None:
        status, payload = self.request("/api/observations?source_kind=screenshot_extraction")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 15)
        self.assertTrue(all(x["unit"] is None for x in payload["items"]))
        status, payload = self.request("/api/observations?source_kind=simulated_replay&point_id=GNSS-01")
        self.assertEqual(payload["total"], 19)
        status, analytics_payload = self.request("/api/analytics?point_id=GNSS-01&as_of=" + urllib.parse.quote(FINAL_AS_OF, safe=""))
        self.assertEqual(status, 200)
        self.assertEqual(analytics_payload["selected"]["latest_value"], 49.0)
        self.assertEqual(len(analytics_payload["comparison"]["rows"]), 5)
        self.assertEqual(analytics_payload["zone_results"]["东帮示范坡面"]["level"], "orange")
        with urllib.request.urlopen(self.base + "/api/observations/export.csv", timeout=10) as resp:
            csv_bytes = resp.read()
            self.assertIn("point_id", csv_bytes.decode("utf-8-sig").splitlines()[0])
            self.assertGreater(len(csv_bytes), 2000)

    def test_api_full_closed_loop_and_error_contract(self) -> None:
        status, bad = self.request("/api/runs", "POST", {"as_of": "2026-01-01T00:00:00+08:00", "zone": "东帮示范坡面"})
        self.assertEqual(status, 400)
        self.assertFalse(bad["ok"])
        self.assertIn("没有可用", bad["error"])

        status, created = self.request("/api/runs", "POST", {"as_of": SPIKE_AS_OF, "zone": "东帮示范坡面"})
        self.assertEqual(status, 200)
        spike = created["run"]
        self.assertEqual(spike["risk_level"], "yellow")
        status, approved = self.request(f"/api/runs/{spike['id']}/approve-execute", "POST", {"actor": "自动化测试"})
        self.assertEqual(status, 200)
        wo = approved["work_order"]
        self.assertEqual(wo["status"], "awaiting_feedback")
        status, fb = self.request(
            f"/api/work-orders/{wo['id']}/feedback",
            "POST",
            {"outcome": "false_positive", "cause": "单点跳变", "comment": "自动化测试反馈"},
        )
        self.assertEqual(status, 200)
        proposal = fb["proposal"]
        self.assertIsNotNone(proposal)
        self.assertEqual(proposal["candidate_version"], "v2")
        status, conflict = self.request(f"/api/work-orders/{wo['id']}/feedback", "POST", {"outcome": "confirmed"})
        self.assertEqual(status, 409)
        self.assertFalse(conflict["ok"])
        status, approved_rule = self.request(f"/api/proposals/{proposal['id']}/approve", "POST", {"actor": "自动化测试"})
        self.assertEqual(status, 200)
        self.assertEqual(approved_rule["active_rule"]["version"], "v2")
        status, rules_payload = self.request("/api/rules")
        self.assertEqual(rules_payload["active"]["version"], "v2")
        self.assertEqual({v["version"]: v["status"] for v in rules_payload["versions"]}, {"v2": "active", "v1": "archived"})
        status, after = self.request("/api/runs", "POST", {"as_of": SPIKE_AS_OF, "zone": "东帮示范坡面"})
        self.assertEqual(after["run"]["risk_level"], "none")
        self.assertEqual(after["run"]["status"], "data_quality_review")
        status, reset = self.request("/api/demo/reset", "POST", {})
        self.assertEqual(status, 200)
        # 重置接口现在是“清空全部业务数据”，不再重新导入演示夹具
        self.assertEqual(reset["observations"], 0)
        self.assertEqual(reset["evidence"], 0)
        status, dash = self.request("/api/dashboard")
        self.assertEqual(dash["active_rule"]["version"], "v1")
        self.assertEqual(dash["stats"]["risk_runs"], 0)
        self.assertEqual(dash["stats"]["evidence_total"], 0)
        self.assertEqual(dash["evidence"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
