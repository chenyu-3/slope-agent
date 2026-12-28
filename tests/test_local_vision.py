from __future__ import annotations

import base64
import io
import json
import os
import shutil
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import local_service, model_config
from app.agent import AgentError, Conflict
from app.db import Database
from app.local_vision import analyze_image, extract_candidates
from tests.support import reset_demo_fixture as reset_demo
from app.server import make_server

DATA_DIR = ROOT / "data"


def _remove_sqlite(path: Path) -> None:
    for candidate in (path, Path(str(path) + "-journal"), Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


def make_test_screenshot() -> Image.Image:
    """生成一张全新的、未登记的模拟现场截图，用来证明不是只回放 4 张预置图。"""
    img = Image.new("RGB", (1200, 720), "#f4f8fb")
    d = ImageDraw.Draw(img)
    fonts = Path("C:/Windows/Fonts")
    f_title = ImageFont.truetype(str(fonts / "msyhbd.ttc"), 46)
    f_text = ImageFont.truetype(str(fonts / "msyh.ttc"), 34)
    d.text((60, 40), "露天矿边坡监测日报", font=f_title, fill="#102d44")
    d.text((60, 140), "测点：GNSS-07  东帮+720", font=f_text, fill="#294c63")
    d.text((60, 200), "监测时间：2026-12-24 10:30:00", font=f_text, fill="#294c63")
    d.rounded_rectangle((60, 300, 480, 460), radius=20, fill="#e1f7f1")
    d.text((90, 322), "累计位移", font=f_text, fill="#0f766e")
    d.text((90, 380), "36.8 mm", font=f_title, fill="#0f5132")
    d.rounded_rectangle((520, 300, 940, 460), radius=20, fill="#fff4df")
    d.text((550, 322), "变化速度", font=f_text, fill="#b45309")
    d.text((550, 380), "+5.2 mm/天", font=f_title, fill="#92400e")
    d.rounded_rectangle((980, 300, 1140, 460), radius=20, fill="#fff7d6")
    d.text((1005, 330), "预警等级", font=f_text, fill="#92400e")
    d.text((1005, 392), "黄色", font=f_title, fill="#92400e")
    return img


def data_url_for(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class LocalVisionCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_model_settings = model_config.SETTINGS_FILE
        self._env_backup = {k: os.environ.pop(k, None) for k in ("SLOPE_AGENT_LLM_BASE_URL", "SLOPE_AGENT_LLM_MODEL", "SLOPE_AGENT_LLM_API_KEY", "SLOPE_AGENT_LLM_ENABLED")}
        model_config.SETTINGS_FILE = DATA_DIR / "_test_local_vision_model_none.json"
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        self.db_path = DATA_DIR / "_test_local.db"
        _remove_sqlite(self.db_path)
        self.db = Database(self.db_path)
        reset_demo(self.db)

    def tearDown(self) -> None:
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        model_config.SETTINGS_FILE = self._orig_model_settings
        for k, v in self._env_backup.items():
            if v is not None:
                os.environ[k] = v
        _remove_sqlite(self.db_path)
        shutil.rmtree(local_service.uploads_dir(self.db), ignore_errors=True)

    def test_new_unseen_screenshot_is_ocred_locally_and_becomes_review_draft(self) -> None:
        img = make_test_screenshot()
        analysis = local_service.analyze_upload(self.db, "现场日报.png", data_url_for(img))
        self.assertEqual(analysis["status"], "needs_review")
        self.assertEqual(analysis["original_filename"], "现场日报.png")
        self.assertEqual(analysis["analysis"]["privacy"], "local_only")
        self.assertIn("本机", analysis["analysis"]["summary"])
        self.assertGreaterEqual(analysis["analysis"]["token_count"], 7)
        drafts = analysis["draft_records"]
        metrics = {r["metric"]: r for r in drafts}
        self.assertIn("cumulative_displacement_mm", metrics)
        self.assertIn("displacement_rate_mm_per_day", metrics)
        cumulative, rate = metrics["cumulative_displacement_mm"], metrics["displacement_rate_mm_per_day"]
        self.assertAlmostEqual(cumulative["value"], 36.8, places=2)
        self.assertEqual(cumulative["unit"], "mm")
        self.assertEqual(cumulative["point_id"], "GNSS-07")
        self.assertEqual(cumulative["observed_at"], "2026-12-24T10:30:00+08:00")
        self.assertTrue(cumulative["time_from_image"])
        self.assertFalse(cumulative["unit_assumed"])
        self.assertAlmostEqual(rate["value"], 5.2, places=2)
        self.assertEqual(rate["unit"], "mm/d")
        self.assertGreater(cumulative["confidence"], 0.7)
        self.assertTrue((local_service.uploads_dir(self.db) / analysis["stored_filename"]).is_file())
        # 识别草稿在人工确认前不得进入数据表
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='local_image_ocr'"), 0)

    def test_human_confirms_drafts_then_observations_and_rule_hint_are_created(self) -> None:
        analysis = local_service.analyze_upload(self.db, "现场日报.png", data_url_for(make_test_screenshot()))
        records = analysis["draft_records"]
        for r in records:
            r["point_name"] = "东帮 GNSS-07"
        confirmed = local_service.confirm_analysis(self.db, analysis["id"], records)
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertEqual(confirmed["confirmed_count"], 2)
        self.assertEqual(len(confirmed["records"]), 2)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='local_image_ocr'"), 2)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM observations WHERE quality_flag='ocr_confirmed'"), 2)
        obs = self.db.one("SELECT * FROM observations WHERE source_kind='local_image_ocr' AND metric='cumulative_displacement_mm'")
        self.assertEqual(obs["point_id"], "GNSS-07")
        self.assertEqual(obs["point_name"], "东帮 GNSS-07")
        self.assertEqual(obs["value"], 36.8)
        self.assertEqual(obs["unit"], "mm")
        checks = {c["metric"]: c for c in confirmed["rule_checks"]}
        self.assertEqual(checks["cumulative_displacement_mm"]["level"], "yellow")
        self.assertEqual(checks["cumulative_displacement_mm"]["threshold"], 30.0)
        self.assertEqual(checks["displacement_rate_mm_per_day"]["level"], "blue")
        self.assertIn("单张截图", checks["cumulative_displacement_mm"]["note"])
        with self.assertRaises(Conflict):
            local_service.confirm_analysis(self.db, analysis["id"], records)

    def test_manual_correction_of_unit_assumed_and_validation(self) -> None:
        analysis = local_service.analyze_upload(self.db, "现场日报.png", data_url_for(make_test_screenshot()))
        records = analysis["draft_records"]
        records[0]["value"] = "not-a-number"
        with self.assertRaises(AgentError):
            local_service.confirm_analysis(self.db, analysis["id"], records)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM local_records"), 0)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='local_image_ocr'"), 0)

    def test_invalid_upload_is_rejected_with_plain_message(self) -> None:
        with self.assertRaises(AgentError) as ctx:
            local_service.analyze_upload(self.db, "not-image.txt", "data:text/plain;base64,aGVsbG8=")
        self.assertIn("PNG", str(ctx.exception))
        with self.assertRaises(AgentError) as ctx2:
            local_service.analyze_upload(self.db, "bad.png", "data:image/png;base64,aGVsbG8=")
        self.assertIn("图片", str(ctx2.exception))

    def test_discard_draft_removes_image_and_keeps_data_clean(self) -> None:
        analysis = local_service.analyze_upload(self.db, "现场日报.png", data_url_for(make_test_screenshot()))
        path = local_service.uploads_dir(self.db) / analysis["stored_filename"]
        self.assertTrue(path.is_file())
        out = local_service.discard_analysis(self.db, analysis["id"])
        self.assertTrue(out["ok"])
        self.assertFalse(path.exists())
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM local_records"), 0)

    def test_local_ocr_is_independent_of_huawei_provider(self) -> None:
        # 本机识图不需要云端配置；result 中明示 local_only，且不读取任何云端环境变量。
        result, prepared = analyze_image(make_test_screenshot(), "2026-12-24T15:00:00+08:00")
        self.assertEqual(result["privacy"], "local_only")
        self.assertIn("RapidOCR", result["engine"])
        self.assertEqual(prepared.mode, "RGB")
        self.assertEqual(len(result["candidates"]), 2)

    def test_rule_extraction_does_not_treat_menu_counts_or_y_axis_as_displacement(self) -> None:
        tokens = [
            {"i": 0, "text": "降雨量(1)", "score": 0.95, "cx": 20, "cy": 10, "h": 20},
            {"i": 1, "text": "深部位移(4)", "score": 0.95, "cx": 20, "cy": 60, "h": 20},
            {"i": 2, "text": "GNSS位移(3)", "score": 0.95, "cx": 20, "cy": 110, "h": 20},
            {"i": 3, "text": "总位移：2mm  △Y：-7mm", "score": 0.92, "cx": 220, "cy": 210, "h": 22},
        ]
        candidates = extract_candidates(tokens, [], "2026-12-28T15:00:00+08:00")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["metric"], "cumulative_displacement_mm")
        self.assertEqual(candidates[0]["value"], 2.0)  # 取紧邻“总位移”的 2mm，不把后面的 △Y:-7mm 当累计位移


class LocalVisionApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_model_settings = model_config.SETTINGS_FILE
        self._env_backup = {k: os.environ.pop(k, None) for k in ("SLOPE_AGENT_LLM_BASE_URL", "SLOPE_AGENT_LLM_MODEL", "SLOPE_AGENT_LLM_API_KEY", "SLOPE_AGENT_LLM_ENABLED")}
        model_config.SETTINGS_FILE = DATA_DIR / "_test_local_api_model_none.json"
        model_config.SETTINGS_FILE.unlink(missing_ok=True)
        self.db_path = DATA_DIR / "_test_local_api.db"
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
        model_config.SETTINGS_FILE = self._orig_model_settings
        for k, v in self._env_backup.items():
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

    def test_upload_analyze_image_history_confirm_and_data_center_stats(self) -> None:
        img = make_test_screenshot()
        status, resp = self.request("/api/local/analyze", "POST", {"filename": "新现场截图.png", "data_url": data_url_for(img)})
        self.assertEqual(status, 200)
        a = resp["analysis"]
        self.assertEqual(a["status"], "needs_review")
        self.assertEqual(len(a["draft_records"]), 2)
        with urllib.request.urlopen(self.base + a["image_url"], timeout=10) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.read(8), b"\x89PNG\r\n\x1a\n")
        status, hist = self.request("/api/local/history")
        self.assertEqual(status, 200)
        self.assertEqual(len(hist["items"]), 1)
        recs = a["draft_records"]
        status, saved = self.request(f"/api/local/{a['id']}/confirm", "POST", {"records": recs})
        self.assertEqual(status, 200)
        self.assertEqual(saved["analysis"]["status"], "confirmed")
        self.assertEqual(saved["analysis"]["confirmed_count"], 2)
        status, dash = self.request("/api/dashboard")
        self.assertEqual(dash["stats"]["local_image_records"], 2)
        self.assertEqual(dash["stats"]["observation_total"], 112)
        status, obs = self.request("/api/observations?source_kind=local_image_ocr")
        self.assertEqual(obs["total"], 2)
        self.assertTrue(all(x["source_label"] == "识图确认" for x in obs["items"]))
        # 保存后不能再次确认
        status, conflict = self.request(f"/api/local/{a['id']}/confirm", "POST", {"records": recs})
        self.assertEqual(status, 409)
        self.assertFalse(conflict["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
