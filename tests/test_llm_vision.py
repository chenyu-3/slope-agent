from __future__ import annotations

import base64
import io
import json
import os
import shutil
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import chat, llm, llm_vision, local_service, model_config
from app.db import Database
from tests.support import reset_demo_fixture as reset_demo
from tests.test_llm_chat import IsolatedSettingsMixin
from tests.test_local_vision import _remove_sqlite, data_url_for, make_test_screenshot

DATA_DIR = ROOT / "data"


def sample_vision_payload() -> dict:
    return {
        "page_type": "monitoring_table",
        "title": "露天矿边坡监测日报",
        "summary": "一张展示东帮测点位移与变化速度的监测日报。",
        "capabilities": ["监测数据查看", "预警提示"],
        "lines": [
            {"text": "露天矿边坡监测日报", "confidence": 0.99},
            {"text": "测点：GNSS-07  东帮+720", "confidence": 0.98},
            {"text": "监测时间：2026-12-24 10:30:00", "confidence": 0.98},
            {"text": "累计位移", "confidence": 0.99},
            {"text": "36.8 mm", "confidence": 0.98},
            {"text": "变化速度", "confidence": 0.99},
            {"text": "+5.2 mm/天", "confidence": 0.97},
            {"text": "预警等级", "confidence": 0.99},
            {"text": "黄色", "confidence": 0.99},
        ],
        "readings": [
            {
                "metric": "cumulative_displacement_mm", "point_id": "GNSS-07", "point_name": "东帮 GNSS-07",
                "value": 36.8, "unit": "mm", "raw_value": "36.8", "raw_unit": "mm",
                "observed_at": "2026-12-24T10:30:00+08:00", "confidence": 0.97, "evidence": "累计位移 36.8 mm",
            },
            {
                "metric": "displacement_rate_mm_per_day", "point_id": "GNSS-07", "point_name": "东帮 GNSS-07",
                "value": 5.2, "unit": "mm/d", "raw_value": "+5.2", "raw_unit": "mm/天",
                "observed_at": "2026-12-24T10:30:00+08:00", "confidence": 0.96, "evidence": "变化速度 +5.2 mm/天",
            },
        ],
        "limitations": ["截图较小，个别小字可能看错"],
    }


class FakeVisionHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {}
        srv = self.server
        msgs = body.get("messages") or []
        last = msgs[-1].get("content") if msgs else ""
        is_vision = isinstance(last, list) and any(isinstance(part, dict) and part.get("type") == "image_url" for part in last)
        srv.requests.append({"headers": {k.lower(): v for k, v in self.headers.items()}, "body": body, "is_vision": is_vision})
        if is_vision and srv.vision_error_code:
            payload = {"error": {"message": srv.vision_error_message}}
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(srv.vision_error_code)
        else:
            content = srv.vision_reply if is_vision else srv.text_reply
            payload = {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args) -> None:
        return


class FakeVisionServer:
    def __init__(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeVisionHandler)
        self.httpd.daemon_threads = True
        self.httpd.requests = []
        self.httpd.vision_reply = json.dumps(sample_vision_payload(), ensure_ascii=False)
        self.httpd.text_reply = "已根据本地 OCR 兜底结果整理。"
        self.httpd.vision_error_code = 0
        self.httpd.vision_error_message = "vision input is not supported by this model"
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


class VisionNormalizationTests(unittest.TestCase):
    def _normalize(self, payload: dict) -> dict:
        settings = {"model": "vision-model", "base_url": "https://api.example.com/v1"}
        return llm_vision.normalize_vision_payload(payload, settings, 1234.5, (1200, 720), (1200, 720), "2026-12-24T15:00:00+08:00", provider_label="测试服务商", local_endpoint=False)

    def test_normalizes_structured_vision_json_and_marks_provenance(self) -> None:
        result = self._normalize(sample_vision_payload())
        self.assertEqual(result["recognition_mode"], "llm_vision")
        self.assertEqual(result["engine_short"], "大模型视觉")
        self.assertEqual(result["privacy"], "sent_to_model")
        self.assertEqual(result["model"], "vision-model")
        self.assertIn("测试服务商", result["engine"])
        self.assertEqual(result["token_count"], 9)
        self.assertEqual(len(result["lines"]), 9)
        self.assertEqual(len(result["candidates"]), 2)
        self.assertAlmostEqual(result["avg_confidence"], sum(x["confidence"] for x in result["lines"]) / 9, places=3)
        self.assertEqual([c["temp_id"] for c in result["candidates"]], ["r1", "r2"])
        c, r = result["candidates"]
        self.assertEqual(c["metric"], "cumulative_displacement_mm")
        self.assertEqual(c["point_id"], "GNSS-07")
        self.assertAlmostEqual(c["value"], 36.8)
        self.assertEqual(c["unit"], "mm")
        self.assertEqual(c["observed_at"], "2026-12-24T10:30:00+08:00")
        self.assertTrue(c["time_from_image"])
        self.assertFalse(c["unit_assumed"])
        self.assertAlmostEqual(r["value"], 5.2)
        self.assertEqual(r["unit"], "mm/d")
        self.assertEqual(r["metric_label"], "变化速度")
        self.assertIn("大模型视觉识别判断", result["summary"])
        self.assertIn("模型可能看错", "".join(result["limitations"]))
        self.assertIn("模型自述的不确定之处", "".join(result["limitations"]))
        self.assertNotIn("没有上传", result["summary"])

    def test_validates_units_values_and_drops_bad_or_unknown_readings(self) -> None:
        payload = {
            "page_type": "unknown_weird",
            "lines": [{"text": "累计位移 3.6 cm"}, {"text": "变化速度 1.2 cm/天"}, {"text": "裂缝宽度 4.5"}, {"text": "日期 2026-12-24"}],
            "readings": [
                {"metric": "cumulative_displacement_mm", "value": "3.6", "unit": "cm", "raw_value": "3.6", "raw_unit": "cm", "confidence": 92},
                {"metric": "displacement_rate_mm_per_day", "value": 1.2, "unit": "cm/天", "raw_value": "1.2", "raw_unit": "cm/天", "observed_at": "2026-12-24 10:30", "confidence": "bad"},
                {"metric": "crack_width_mm", "value": 4.5, "unit": "", "raw_value": "4.5"},
                {"metric": "crack_width_mm", "value": "abc", "unit": "mm"},
                {"metric": "temperature_c", "value": 30, "unit": "C"},
                {"metric": "cumulative_displacement_mm", "value": 1, "unit": "mm", "point_id": "GNSS-01"},
                {"metric": "cumulative_displacement_mm", "value": 1, "unit": "mm", "point_id": "GNSS-01"},
            ],
            "limitations": ["没写单位的裂缝宽度可能不可靠"],
        }
        result = self._normalize(payload)
        self.assertEqual(result["category_label"], "暂未确定页面类型")
        self.assertEqual(len(result["candidates"]), 4)  # 3条有效读数，重复的 GNSS-01=1mm 去重为一条
        c, r, crack, dup = result["candidates"]
        self.assertAlmostEqual(c["value"], 36.0)
        self.assertEqual(c["unit"], "mm")
        self.assertFalse(c["unit_assumed"])
        self.assertEqual(c["confidence"], 0.92)
        self.assertAlmostEqual(r["value"], 12.0)
        self.assertEqual(r["unit"], "mm/d")
        self.assertIn("10:30:00", r["observed_at"])
        self.assertEqual(r["confidence"], 0.5)  # 无效置信度回退为平均程度，不当成高把握
        self.assertAlmostEqual(crack["value"], 4.5)
        self.assertTrue(crack["unit_assumed"])
        self.assertEqual(len([x for x in result["candidates"] if x["point_id"] == "GNSS-01"]), 1)

    def test_other_monitoring_items_are_preserved_instead_of_silently_dropped(self) -> None:
        payload = {
            "page_type": "monitoring_table",
            "lines": [{"text": "渗压2 2024-02-01 14:00:00 18.30 69.48 113.77 正常", "confidence": 0.96}],
            "readings": [
                # 模型不按约定把其他监测项塞进 readings：服务端也要保留，而不是丢弃
                {"metric": "seepage_pressure", "metric_label": "渗压", "point_id": "渗压2", "value": "69.48", "unit": "kPa", "observed_at": "2024-02-01T14:00:00+08:00", "confidence": 0.95, "evidence": "渗压2 ... 69.48"},
                {"metric": "temperature_c", "metric_label": "温度", "value": 18.30, "unit": "℃", "confidence": 0.93},
            ],
            "other_readings": [
                {"metric_label": "水位高程", "point_name": "渗压2", "value": "113.77", "unit": "m", "confidence": 0.94},
                {"metric_label": "水位高程", "point_name": "渗压2", "value": "113.77", "unit": "m", "confidence": 0.94},  # 重复
            ],
        }
        result = self._normalize(payload)
        self.assertEqual(result["candidates"], [])  # 四类边坡可保存指标没有
        self.assertEqual(len(result["other_readings"]), 3)
        labels = [x["metric_label"] for x in result["other_readings"]]
        self.assertEqual(labels, ["水位高程", "渗压", "温度"])
        values = {x["metric_label"]: (x["value"], x["unit"]) for x in result["other_readings"]}
        self.assertEqual(values["渗压"], (69.48, "kPa"))
        self.assertEqual(values["温度"], (18.3, "℃"))
        self.assertEqual(values["水位高程"], (113.77, "m"))
        self.assertIn("另外识别到 3 条其他监测项", result["summary"])
        self.assertIn("其他监测项", result["summary"])

    def test_empty_or_non_object_payload_is_rejected(self) -> None:
        with self.assertRaises(llm.ModelError):
            self._normalize({"lines": [], "readings": []})
        with self.assertRaises(llm.ModelError):
            self._normalize([])  # type: ignore[arg-type]
        with self.assertRaises(llm.ModelError):
            self._normalize({"readings": [{"metric": "unknown", "value": 1}]})


class VisionConfigTests(IsolatedSettingsMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._isolate_model_settings("vision_config")

    def tearDown(self) -> None:
        self._restore_model_settings()

    def test_vision_engine_is_saved_and_requires_enabled_model(self) -> None:
        base = {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "sk-vision-test"}
        with self.assertRaises(model_config.ModelSettingsError) as ctx:
            model_config.save_settings({**base, "enabled": True, "vision_engine": "magic"})
        self.assertIn("图片识别方式", str(ctx.exception))
        with self.assertRaises(model_config.ModelSettingsError) as ctx2:
            model_config.save_settings({**base, "enabled": False, "vision_engine": "llm"})
        self.assertIn("启用大模型回答", str(ctx2.exception))
        status = model_config.save_settings({**base, "enabled": True, "vision_engine": "llm"})
        self.assertEqual(status["vision_engine"], "llm")
        self.assertTrue(status["vision_active"])
        self.assertIn("原始截图", status["detail"])
        saved = json.loads(model_config.SETTINGS_FILE.read_text(encoding="utf-8"))
        self.assertEqual(saved["vision_engine"], "llm")
        local = model_config.save_settings({**base, "enabled": True, "vision_engine": "local"})
        self.assertEqual(local["vision_engine"], "local")
        self.assertFalse(local["vision_active"])
        self.assertTrue(local["active"])
        # 再次只改开关未带 vision_engine 时沿用已保存的 local
        disabled = model_config.save_settings({**base, "enabled": False})
        self.assertEqual(disabled["vision_engine"], "local")
        self.assertFalse(disabled["active"])
        cleared = model_config.clear_saved_settings()
        self.assertEqual(cleared["vision_engine"], "local")
        self.assertFalse(cleared["vision_active"])


class VisionOcrIntegrationTests(IsolatedSettingsMixin, unittest.TestCase):
    def setUp(self) -> None:
        self._isolate_model_settings("vision_integration")
        self.fake = FakeVisionServer()
        self.db_path = DATA_DIR / "_test_llm_vision.db"
        _remove_sqlite(self.db_path)
        self.db = Database(self.db_path)
        reset_demo(self.db)

    def tearDown(self) -> None:
        self.fake.close()
        _remove_sqlite(self.db_path)
        shutil.rmtree(local_service.uploads_dir(self.db), ignore_errors=True)
        self._restore_model_settings()

    def _activate(self) -> None:
        model_config.save_settings({"base_url": self.fake.base_url, "model": "fake-vision", "api_key": "sk-vision-secret", "timeout": 30, "temperature": 0.4, "enabled": True, "vision_engine": "llm"})

    def test_upload_uses_vision_model_sends_real_image_and_returns_editable_drafts(self) -> None:
        self._activate()
        status = model_config.public_status()
        self.assertTrue(status["vision_active"])
        analysis = local_service.analyze_upload(self.db, "视觉模型测试.png", data_url_for(make_test_screenshot()))
        result = analysis["analysis"]
        self.assertEqual(analysis["status"], "needs_review")
        self.assertEqual(result["recognition_mode"], "llm_vision")
        self.assertEqual(result["requested_engine"], "llm_vision")
        self.assertEqual(result["engine_short"], "大模型视觉")
        self.assertEqual(result["model"], "fake-vision")
        self.assertIn("fake-vision", result["engine"])
        self.assertEqual(result["privacy"], "local_model")  # fake server 在本机回环，真实远程会标 sent_to_model
        self.assertEqual(result["token_count"], 9)
        self.assertEqual(len(analysis["draft_records"]), 2)
        drafts = {d["metric"]: d for d in analysis["draft_records"]}
        self.assertAlmostEqual(drafts["cumulative_displacement_mm"]["value"], 36.8)
        self.assertAlmostEqual(drafts["displacement_rate_mm_per_day"]["value"], 5.2)
        self.assertEqual(drafts["cumulative_displacement_mm"]["point_id"], "GNSS-07")
        self.assertEqual(drafts["cumulative_displacement_mm"]["observed_at"], "2026-12-24T10:30:00+08:00")
        self.assertTrue(all(d["needs_review"] for d in analysis["draft_records"]))
        # 尚未人工确认，不入观测表
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='local_image_ocr'"), 0)
        self.assertEqual(len(self.fake.requests), 1)
        req = self.fake.requests[0]
        self.assertTrue(req["is_vision"])
        self.assertEqual(req["headers"]["authorization"], "Bearer sk-vision-secret")
        self.assertEqual(req["body"]["model"], "fake-vision")
        self.assertEqual(req["body"]["max_tokens"], 8192)
        self.assertEqual(req["body"]["temperature"], 0.0)
        self.assertEqual(req["body"]["response_format"], {"type": "json_object"})
        msgs = req["body"]["messages"]
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("只返回一个合法 JSON", msgs[0]["content"])
        self.assertIn("other_readings", msgs[0]["content"])
        parts = msgs[-1]["content"]
        self.assertEqual(parts[0]["type"], "text")
        self.assertEqual(parts[1]["type"], "image_url")
        image_url = parts[1]["image_url"]["url"]
        self.assertTrue(image_url.startswith("data:image/png;base64,"))
        sent = base64.b64decode(image_url.split(",", 1)[1])
        self.assertTrue(sent.startswith(b"\x89PNG"))
        with Image.open(io.BytesIO(sent)) as sent_image:
            self.assertEqual(sent_image.size, (1200, 720))
        self.assertNotIn("sk-vision-secret", json.dumps(req["body"], ensure_ascii=False))
        # 人工确认仍然走原有校验与入库路径
        saved = local_service.confirm_analysis(self.db, analysis["id"], analysis["draft_records"])
        self.assertEqual(saved["status"], "confirmed")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='local_image_ocr'"), 2)
        obs = self.db.one("SELECT * FROM observations WHERE metric='cumulative_displacement_mm' AND source_kind='local_image_ocr'")
        self.assertEqual(obs["unit"], "mm")
        self.assertEqual(obs["quality_flag"], "ocr_confirmed")
        checks = {c["metric"]: c for c in saved["rule_checks"]}
        self.assertEqual(checks["cumulative_displacement_mm"]["level"], "yellow")

    def test_chat_attachment_uses_vision_result_without_second_text_rewrite(self) -> None:
        self._activate()
        img = make_test_screenshot()
        res = chat.send_message(self.db, None, "帮我看看这张截图", {"filename": "对话视觉截图.png", "data_url": data_url_for(img)})
        reply = res["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["intent"], "image_analysis")
        self.assertEqual(reply["meta"]["engine"], "llm_vision")
        self.assertEqual(reply["meta"]["analysis_engine"], "llm_vision")
        self.assertEqual(reply["meta"]["model"], "fake-vision")
        self.assertEqual(reply["meta"]["action"]["type"], "open_local")
        self.assertIn("我已经用接入的大模型", reply["content"])
        self.assertIn("fake-vision", reply["content"])
        self.assertIn("GNSS-07", reply["content"])
        self.assertIn("36.8 mm", reply["content"])
        self.assertNotIn("sk-vision-secret", json.dumps(res, ensure_ascii=False))
        # 只调用一次视觉补全，不再额外发一次文字润色请求；请求中是真正的 image_url
        self.assertEqual(len(self.fake.requests), 1)
        self.assertTrue(self.fake.requests[0]["is_vision"])
        aid = reply["meta"]["action"]["id"]
        self.assertEqual(local_service.get_local_analysis(self.db, aid)["analysis"]["recognition_mode"], "llm_vision")

    def test_vision_failure_falls_back_to_local_ocr_with_clear_reason_and_still_reviews(self) -> None:
        self._activate()
        self.fake.httpd.vision_error_code = 400
        self.fake.httpd.vision_error_message = "vision input is not supported by this model"
        analysis = local_service.analyze_upload(self.db, "不支持视觉的模型.png", data_url_for(make_test_screenshot()))
        result = analysis["analysis"]
        self.assertEqual(result["recognition_mode"], "local_fallback")
        self.assertEqual(result["requested_engine"], "llm_vision")
        self.assertEqual(result["engine_short"], "本机 OCR 兜底")
        self.assertEqual(result["privacy"], "local_only")
        self.assertIn("400", result["fallback_reason"])
        self.assertIn("大模型识图这次没有成功", result["summary"])
        self.assertIn("本机 RapidOCR", " ".join(result["limitations"]))
        drafts = {d["metric"]: d for d in analysis["draft_records"]}
        self.assertIn("cumulative_displacement_mm", drafts)
        self.assertAlmostEqual(drafts["cumulative_displacement_mm"]["value"], 36.8)
        self.assertEqual(len(self.fake.requests), 1)
        self.assertTrue(self.fake.requests[0]["is_vision"])
        # 对话里使用同一失败回退：错误保留在 meta，可选文字模型继续整理; 原始回退结果仍是人工待核对草稿
        chat_res = chat.send_message(self.db, None, "看看这张截图", {"filename": "兜底.png", "data_url": data_url_for(make_test_screenshot())})
        reply = chat_res["conversation"]["messages"][-1]
        self.assertEqual(reply["meta"]["analysis_engine"], "local_fallback")
        self.assertIn("400", reply["meta"]["analysis_fallback_reason"])
        self.assertEqual(reply["meta"]["action"]["type"], "open_local")
        self.assertEqual(reply["meta"]["engine"], "llm")
        self.assertTrue(self.fake.requests[-1]["is_vision"] is False)  # 文字润色请求不包含图片
        self.assertEqual(len(self.fake.requests), 3)  # 1 次直接上传视觉失败 + 对话1次视觉失败 + 1次纯文字润色
        last_text_request = json.dumps(self.fake.requests[-1]["body"], ensure_ascii=False)
        self.assertNotIn("data:image", last_text_request)

    def test_invalid_vision_json_also_falls_back_instead_of_breaking_upload(self) -> None:
        self._activate()
        self.fake.httpd.vision_reply = "对不起，我暂时无法识别这张图片。"
        analysis = local_service.analyze_upload(self.db, "非JSON回复.png", data_url_for(make_test_screenshot()))
        self.assertEqual(analysis["analysis"]["recognition_mode"], "local_fallback")
        self.assertIn("JSON", analysis["analysis"]["fallback_reason"])
        self.assertEqual(len(analysis["draft_records"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
