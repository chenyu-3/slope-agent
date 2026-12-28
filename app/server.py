from __future__ import annotations

import csv
import io
import json
import mimetypes
import re
import sys
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import agent, analytics, chat, config, llm, local_service, model_config, optimizer, perception, rules as rule_engine
from .db import Database, loads, now_iso
from .domain import (
    ALERT_LEVELS,
    CONTROL_ZONE,
    EAST_ZONE,
    FEEDBACK_OUTCOMES,
    FINAL_AS_OF,
    LEVEL_META,
    SIM_DATES,
    SIM_POINTS,
    SOURCE_LOCAL,
)
from .seed import reset_demo
from .store import get_active_rule, get_local_dates, get_local_snapshots, get_snapshots


def make_handler(db: Database):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SlopeAgent/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write("[%s] %s\n" % (now_iso(), fmt % args))

        # ---------- response helpers ----------
        def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _error(self, status: int, message: str, detail: Any = None) -> None:
            payload: dict[str, Any] = {"ok": False, "error": message}
            if detail is not None:
                payload["detail"] = detail
            self._json(payload, status)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length == 0:
                return {}
            if length > 20_000_000:
                raise agent.AgentError("请求体过大")
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("请求体不是合法 JSON") from exc
            if not isinstance(payload, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return payload

        def _serve_file(self, path: Path) -> None:
            if not path.is_file():
                self._error(404, "文件不存在")
                return
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send(200, path.read_bytes(), ctype)

        # ---------- dispatch ----------
        def do_GET(self) -> None:
            try:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                query = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                if path == "/" or path == "/index.html":
                    self._serve_file(config.STATIC_DIR / "index.html")
                    return
                if path.startswith("/static/"):
                    rel = urllib.parse.unquote(path[len("/static/") :])
                    target = (config.STATIC_DIR / rel).resolve()
                    if not target.is_relative_to(config.STATIC_DIR.resolve()):
                        self._error(403, "禁止访问")
                        return
                    self._serve_file(target)
                    return
                if path.startswith("/evidence/"):
                    filename = Path(urllib.parse.unquote(path[len("/evidence/") :])).name
                    row = db.one("SELECT filename FROM evidence WHERE filename = ?", (filename,))
                    if not row:
                        self._error(404, "界面证据不存在")
                        return
                    self._serve_file(config.EVIDENCE_DIR / filename)
                    return
                if path.startswith("/api/"):
                    if path.startswith("/api/local/images/"):
                        stored = Path(urllib.parse.unquote(path[len("/api/local/images/") :])).name
                        self._serve_file(local_service.get_upload_path(db, stored))
                        return
                    self._api_get(path, query)
                    return
                self._error(404, "页面不存在")
            except Exception as exc:  # noqa: BLE001
                self._handle_exception(exc)

        def do_POST(self) -> None:
            try:
                parsed = urllib.parse.urlparse(self.path)
                payload = self._body()
                self._api_post(parsed.path, payload)
            except Exception as exc:  # noqa: BLE001
                self._handle_exception(exc)

        def _handle_exception(self, exc: Exception) -> None:
            if isinstance(exc, agent.NotFound) or isinstance(exc, KeyError):
                self._error(404, str(exc).strip("'"))
            elif isinstance(exc, agent.Conflict):
                self._error(409, str(exc))
            elif isinstance(exc, (agent.AgentError, ValueError)):
                self._error(400, str(exc))
            elif isinstance(exc, FileNotFoundError):
                self._error(500, str(exc))
            else:
                traceback.print_exc(file=sys.stderr)
                self._error(500, "服务器内部错误", str(exc))

        # ---------- GET API ----------
        def _api_get(self, path: str, query: dict) -> None:
            if path == "/api/health":
                self._json({"ok": True, "app": config.APP_NAME, "provider": config.provider_status(), "time": now_iso()})
                return
            if path == "/api/dashboard":
                self._json(self._dashboard())
                return
            if path == "/api/evidence":
                self._json({"items": self._evidence_list()})
                return
            if path == "/api/points":
                rows = db.query("SELECT * FROM points ORDER BY rowid")
                counts = {r["point_id"]: r["n"] for r in db.query("SELECT point_id, COUNT(*) AS n FROM observations WHERE source_kind='simulated_replay' GROUP BY point_id")}
                for row in rows:
                    row["observation_count"] = counts.get(row["point_id"], 0)
                self._json({"items": rows})
                return
            if path == "/api/observations":
                self._json(self._observations(query))
                return
            if path == "/api/observations/export.csv":
                self._export_csv(query)
                return
            if path == "/api/analytics":
                self._json(self._analytics(query))
                return
            if path == "/api/rules":
                active = get_active_rule(db)
                self._json({"active": active, "versions": agent.list_rule_versions(db), "levels": LEVEL_META})
                return
            if path == "/api/runs":
                kind = query.get("kind") or None
                limit = max(1, min(100, int(query.get("limit", "30"))))
                self._json({"items": agent.list_runs(db, kind=kind, limit=limit)})
                return
            m = re.fullmatch(r"/api/runs/(\d+)", path)
            if m:
                self._json(agent.get_run(db, int(m.group(1))))
                return
            if path == "/api/work-orders":
                rows = db.query("SELECT id FROM work_orders ORDER BY id DESC")
                self._json({"items": [agent.get_work_order(db, r["id"]) for r in rows]})
                return
            m = re.fullmatch(r"/api/work-orders/(\d+)", path)
            if m:
                self._json(agent.get_work_order(db, int(m.group(1))))
                return
            if path == "/api/proposals":
                self._json({"items": agent.list_proposals(db)})
                return
            if path == "/api/local/history":
                self._json({"items": local_service.list_local_analyses(db, limit=12)})
                return
            if path == "/api/chat/model/status":
                self._json({"status": model_config.public_status()})
                return
            if path == "/api/chat/conversations":
                self._json({"items": chat.list_conversations(db)})
                return
            m = re.fullmatch(r"/api/chat/conversations/(\d+)", path)
            if m:
                self._json({"conversation": chat.get_conversation(db, int(m.group(1)))})
                return
            m = re.fullmatch(r"/api/local/(\d+)", path)
            if m:
                self._json({"analysis": local_service.get_local_analysis(db, int(m.group(1)))})
                return
            if path == "/api/demo/config":
                has_sim = db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='simulated_replay'") > 0
                local_dates = get_local_dates(db) if not has_sim else []
                local_snapshots = get_local_snapshots(db, get_active_rule(db)) if local_dates else []
                data_mode = "simulated_replay" if has_sim else ("local_ocr" if local_dates else "empty")
                self._json(
                    {
                        "data_mode": data_mode,
                        "final_as_of": FINAL_AS_OF if has_sim else (local_dates[-1] if local_dates else None),
                        "spike_as_of": "2026-12-09T08:00:00+08:00" if has_sim else None,
                        "dates": SIM_DATES if has_sim else local_dates,
                        "zones": [EAST_ZONE, CONTROL_ZONE] if has_sim else (["截图识图确认"] if local_snapshots else []),
                        "points": SIM_POINTS if has_sim else [
                            {"point_id": s["point_id"], "point_name": s["point_name"], "zone": s["zone"], "sensor_type": s["sensor_type"], "role": s["role"]}
                            for s in local_snapshots
                        ],
                        "outcomes": FEEDBACK_OUTCOMES,
                        "levels": LEVEL_META,
                        "max_upload_mb": max(1, config.MAX_UPLOAD_BYTES // 1024 // 1024),
                    }
                )
                return
            self._error(404, "接口不存在")

        def _evidence_list(self) -> list[dict]:
            rows = db.query(
                "SELECT * FROM evidence ORDER BY CASE id WHEN 'fig09' THEN 1 WHEN 'fig12' THEN 2 WHEN 'fig13' THEN 3 ELSE 4 END"
            )
            output = []
            for row in rows:
                item = dict(row)
                analysis = loads(item.pop("analysis_json", None), {})
                item["analysis"] = analysis
                item["image_url"] = "/evidence/" + item["filename"]
                item["dataset_count"] = len(analysis.get("datasets", [])) if analysis else 0
                item["function_summary"] = analysis.get("function_summary") if analysis else None
                item["screen_type"] = analysis.get("screen_type") if analysis else None
                item["sha256_short"] = (item.get("sha256") or "")[:12]
                output.append(item)
            return output

        def _dashboard(self) -> dict:
            active = get_active_rule(db)
            evidence = self._evidence_list()
            stats = {
                "evidence_total": len(evidence),
                "evidence_analyzed": sum(1 for e in evidence if e["status"] == "analyzed"),
                "observation_total": db.scalar("SELECT COUNT(*) FROM observations"),
                "screenshot_observations": db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='screenshot_extraction'"),
                "simulated_observations": db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='simulated_replay'"),
                "local_image_records": db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='local_image_ocr'"),
                "local_analyses": db.scalar("SELECT COUNT(*) FROM live_analyses WHERE status != 'discarded'"),
                "risk_runs": db.scalar("SELECT COUNT(*) FROM agent_runs WHERE kind='risk_assessment'"),
                "work_orders": db.scalar("SELECT COUNT(*) FROM work_orders"),
                "awaiting_feedback": db.scalar("SELECT COUNT(*) FROM work_orders WHERE status='awaiting_feedback'"),
                "pending_proposals": db.scalar("SELECT COUNT(*) FROM rule_proposals WHERE status='proposed'"),
                "rule_versions": db.scalar("SELECT COUNT(*) FROM rule_versions"),
            }
            recent_runs = agent.list_runs(db, limit=8)
            work_orders = [agent.get_work_order(db, r["id"]) for r in db.query("SELECT id FROM work_orders ORDER BY id DESC LIMIT 5")]
            return {
                "app": config.APP_NAME,
                "subtitle": config.APP_SUBTITLE,
                "time": now_iso(),
                "provider": config.provider_status(),
                "stats": stats,
                "active_rule": active,
                "evidence": evidence,
                "recent_runs": recent_runs,
                "work_orders": work_orders,
                "proposals": agent.list_proposals(db)[:5],
            }

        def _observation_where(self, query: dict) -> tuple[str, list]:
            clauses, params = [], []
            if query.get("source_kind"):
                clauses.append("source_kind = ?")
                params.append(query["source_kind"])
            if query.get("point_id"):
                clauses.append("point_id = ?")
                params.append(query["point_id"])
            if query.get("metric"):
                clauses.append("metric = ?")
                params.append(query["metric"])
            if query.get("q"):
                clauses.append("(point_id LIKE ? OR point_name LIKE ? OR evidence_id LIKE ?)")
                like = f"%{query['q']}%"
                params += [like, like, like]
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            return where, params

        def _observations(self, query: dict) -> dict:
            where, params = self._observation_where(query)
            limit = max(1, min(500, int(query.get("limit", "300"))))
            total = db.scalar("SELECT COUNT(*) FROM observations" + where, params)
            rows = db.query(
                "SELECT * FROM observations"
                + where
                + " ORDER BY CASE source_kind WHEN 'screenshot_extraction' THEN 0 ELSE 1 END, observed_at DESC, point_id, id LIMIT ?",
                params + [limit],
            )
            for r in rows:
                r["source_label"] = {"screenshot_extraction": "界面截图抽取", "simulated_replay": "仿真回放", "local_image_ocr": "识图确认"}.get(r["source_kind"], r["source_kind"])
                r["unit_display"] = r["unit"] if r["unit"] is not None else "界面未显示"
            return {"items": rows, "total": total, "returned": len(rows)}

        def _export_csv(self, query: dict) -> None:
            where, params = self._observation_where(query)
            rows = db.query("SELECT * FROM observations" + where + " ORDER BY observed_at, point_id, metric", params)
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(["id", "point_id", "point_name", "zone", "sensor_type", "metric", "value", "unit", "observed_at", "source_kind", "evidence_id", "confidence", "quality_flag"])
            for r in rows:
                writer.writerow([r.get(k) if r.get(k) is not None else "" for k in ["id", "point_id", "point_name", "zone", "sensor_type", "metric", "value", "unit", "observed_at", "source_kind", "evidence_id", "confidence", "quality_flag"]])
            body = ("\ufeff" + buffer.getvalue()).encode("utf-8")
            self._send(200, body, "text/csv; charset=utf-8", {"Content-Disposition": 'attachment; filename="slope_agent_observations.csv"'})

        def _analytics(self, query: dict) -> dict:
            active = get_active_rule(db)
            has_sim = db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='simulated_replay'") > 0
            local_dates = [] if has_sim else get_local_dates(db)
            if not has_sim and not local_dates:
                return {
                    "empty": True,
                    "as_of": None,
                    "dates": [],
                    "point_options": [],
                    "selected_point_id": None,
                    "selected": None,
                    "all_snapshots": [],
                    "comparison": None,
                    "zone_results": {},
                    "active_rule": active,
                    "level_meta": LEVEL_META,
                    "source_kind": "simulated_replay",
                    "note": "当前没有可用于趋势分析的累计位移读数。请先上传截图并确认累计位移读数。",
                }
            if not has_sim:
                as_of = query.get("as_of") if query.get("as_of") in local_dates else local_dates[-1]
                snapshots = get_local_snapshots(db, active, as_of)
                if not snapshots:
                    return {"empty": True, "as_of": None, "dates": [], "point_options": [], "selected_point_id": None, "selected": None, "all_snapshots": [], "comparison": None, "zone_results": {}, "active_rule": active, "level_meta": LEVEL_META, "source_kind": SOURCE_LOCAL, "data_mode": "local_ocr", "note": "所选时刻之前没有已确认的累计位移读数。"}
                lookup = {s["point_id"]: s for s in snapshots}
                point_id = query.get("point_id") if query.get("point_id") in lookup else snapshots[0]["point_id"]
                selected = lookup[point_id]
                zones = list(dict.fromkeys(s["zone"] for s in snapshots))
                zone_results = {zone: rule_engine.assess_zone(snapshots, zone, active) for zone in zones}
                for zone_result in zone_results.values():
                    for p in zone_result["points"]:
                        p["quality_issues"] = []
                comparison = analytics.build_comparison(snapshots, zones[0], "")
                return {
                    "empty": False,
                    "data_mode": "local_ocr",
                    "as_of": as_of,
                    "dates": local_dates,
                    "point_options": [{"point_id": s["point_id"], "point_name": s["point_name"], "zone": s["zone"], "sensor_type": s["sensor_type"], "role": s["role"]} for s in snapshots],
                    "selected_point_id": point_id,
                    "selected": selected,
                    "all_snapshots": snapshots,
                    "comparison": comparison,
                    "zone_results": zone_results,
                    "active_rule": active,
                    "level_meta": LEVEL_META,
                    "source_kind": SOURCE_LOCAL,
                    "note": "以下趋势来自你上传截图后人工确认的累计位移读数；只有同一测点存在至少两次不同时间读数时才能计算变化速度。",
                }
            as_of = query.get("as_of") or FINAL_AS_OF
            point_id = query.get("point_id") or "GNSS-01"
            if as_of not in SIM_DATES:
                raise ValueError("as_of 必须为演示回放时间轴上的观测时刻")
            snapshots = get_snapshots(db, as_of, active)
            lookup = {s["point_id"]: s for s in snapshots}
            if point_id not in lookup:
                raise ValueError("未知测点")
            selected = lookup[point_id]
            zone_results = {zone: rule_engine.assess_zone(snapshots, zone, active) for zone in dict.fromkeys(p["zone"] for p in SIM_POINTS)}
            for zone_result in zone_results.values():
                for p in zone_result["points"]:
                    p["quality_issues"] = []  # 质量疑点详见对应 snapshot，避免重复展示
            return {
                "as_of": as_of,
                "dates": SIM_DATES,
                "point_options": [{"point_id": p["point_id"], "point_name": p["point_name"], "zone": p["zone"], "sensor_type": p["sensor_type"], "role": p["role"]} for p in SIM_POINTS],
                "selected_point_id": point_id,
                "selected": selected,
                "all_snapshots": snapshots,
                "comparison": analytics.build_comparison(snapshots, EAST_ZONE, CONTROL_ZONE),
                "zone_results": zone_results,
                "active_rule": active,
                "level_meta": LEVEL_META,
                "source_kind": "simulated_replay",
                "data_mode": "simulated_replay",
                "note": "以下回放序列为教学仿真值，不代表真实矿山监测结果。",
            }

        # ---------- POST API ----------
        def _api_post(self, path: str, payload: dict) -> None:
            if path == "/api/demo/reset":
                self._json(reset_demo(db))
                return
            if path == "/api/chat":
                conversation_id = payload.get("conversation_id")
                try:
                    conversation_id = int(conversation_id) if conversation_id is not None else None
                except (TypeError, ValueError) as exc:
                    raise agent.AgentError("对话编号不正确，请点击“新对话”重新开始。") from exc
                attachment = payload.get("attachment")
                if attachment is not None and not isinstance(attachment, dict):
                    raise agent.AgentError("附件格式不正确，请重新选择图片。")
                result = chat.send_message(db, conversation_id, payload.get("message", ""), attachment)
                self._json({"ok": True, **result})
                return
            if path == "/api/chat/model/save":
                status = model_config.save_settings(payload)
                self._json({"ok": True, "status": status})
                return
            if path == "/api/chat/model/test":
                try:
                    reply, latency_ms = llm.test_chat_connection(model_config.get_settings())
                    self._json({"ok": True, "reply": reply, "latency_ms": latency_ms, "status": model_config.public_status()})
                except llm.ModelError as exc:
                    self._json({"ok": False, "error": str(exc), "status": model_config.public_status()})
                return
            if path == "/api/chat/model/clear":
                self._json({"ok": True, "status": model_config.clear_saved_settings()})
                return
            if path == "/api/local/analyze":
                analysis = local_service.analyze_upload(db, payload.get("filename", "截图.png"), payload.get("data_url", ""))
                self._json({"ok": True, "analysis": analysis})
                return
            m = re.fullmatch(r"/api/local/(\d+)/confirm", path)
            if m:
                saved = local_service.confirm_analysis(db, int(m.group(1)), payload.get("records", []))
                self._json({"ok": True, "analysis": saved})
                return
            m = re.fullmatch(r"/api/local/(\d+)/discard", path)
            if m:
                self._json(local_service.discard_analysis(db, int(m.group(1))))
                return
            m = re.fullmatch(r"/api/evidence/([A-Za-z0-9_-]+)/analyze", path)
            if m:
                result = perception.analyze_evidence(db, m.group(1))
                self._json({"ok": True, **result})
                return
            if path == "/api/evidence/analyze-all":
                results = perception.analyze_all(db)
                self._json({"ok": True, "items": results})
                return
            if path == "/api/runs":
                run = agent.run_assessment(db, as_of=payload.get("as_of") or FINAL_AS_OF, zone=payload.get("zone") or EAST_ZONE, goal=payload.get("goal"))
                self._json({"ok": True, "run": run})
                return
            m = re.fullmatch(r"/api/runs/(\d+)/approve-execute", path)
            if m:
                wo = agent.approve_and_execute(db, int(m.group(1)), actor=payload.get("actor") or "演示值班负责人")
                self._json({"ok": True, "work_order": wo})
                return
            m = re.fullmatch(r"/api/work-orders/(\d+)/feedback", path)
            if m:
                result = agent.submit_feedback(
                    db,
                    int(m.group(1)),
                    outcome=payload.get("outcome", ""),
                    cause=payload.get("cause", ""),
                    comment=payload.get("comment", ""),
                    actor=payload.get("actor") or "演示值班负责人",
                )
                self._json({"ok": True, **result})
                return
            m = re.fullmatch(r"/api/proposals/(\d+)/approve", path)
            if m:
                self._json({"ok": True, **agent.approve_proposal(db, int(m.group(1)), actor=payload.get("actor") or "演示指导教师")})
                return
            m = re.fullmatch(r"/api/proposals/(\d+)/reject", path)
            if m:
                self._json({"ok": True, **agent.reject_proposal(db, int(m.group(1)), actor=payload.get("actor") or "演示指导教师")})
                return
            self._error(404, "接口不存在")

    return Handler


def make_server(host: str = config.HOST, port: int = config.PORT, db: Database | None = None) -> ThreadingHTTPServer:
    db = db or Database()
    db.initialize()
    local_service.uploads_dir(db).mkdir(parents=True, exist_ok=True)
    # 空数据库只建立默认预警标准，不导入任何示例截图或仿真数据。
    if not db.one("SELECT id FROM rule_versions LIMIT 1"):
        reset_demo(db)
    server = ThreadingHTTPServer((host, port), make_handler(db))
    server.daemon_threads = True
    server.db = db  # type: ignore[attr-defined]
    return server


def serve(host: str = config.HOST, port: int = config.PORT) -> None:
    db = Database()
    server = make_server(host, port, db)
    print(f"{config.APP_NAME} 已启动：http://{host}:{port}")
    print(f"运行模式：{config.provider_status()['label']}")
    print(f"数据库：{db.path}")
    print("按 Ctrl+C 停止。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止服务…")
    finally:
        server.server_close()
