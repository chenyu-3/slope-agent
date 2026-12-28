from __future__ import annotations

import hashlib
import time
from datetime import datetime

from . import config, llm
from .catalog import ANALYSIS_FIXTURES, get_fixture
from .db import Database, dumps, now_iso
from .domain import SOURCE_SCREEN
from .store import insert_screenshot_observations


REQUIRED_KEYS = ["screen_type", "function_summary", "datasets"]


def _normalize(payload: dict) -> dict:
    for key in REQUIRED_KEYS:
        if key not in payload:
            raise llm.ModelError(f"模型结果缺少必要字段 {key}。")
    payload.setdefault("screen_title", payload.get("screen_type", "未命名界面"))
    payload.setdefault("primary_users", [])
    payload.setdefault("ui_regions", [])
    payload.setdefault("actions", [])
    payload.setdefault("extracted_records", [])
    payload.setdefault("limitations", [])
    payload.setdefault("confidence", None)
    if not isinstance(payload["datasets"], list):
        raise llm.ModelError("datasets 必须是数组。")
    return payload


def _step(seq: int, phase: str, tool: str, title: str, tool_input: dict, output: dict, started: float) -> dict:
    return {
        "seq": seq,
        "phase": phase,
        "tool": tool,
        "title": title,
        "input": tool_input,
        "output": output,
        "status": "done",
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
    }


def analyze_evidence(db: Database, evidence_id: str, force_offline: bool = False) -> dict:
    """Agent 的感知工具：分析一张真实目标界面截图，并把可结构化记录入库。"""
    evidence = db.one("SELECT * FROM evidence WHERE id = ?", (evidence_id,))
    if not evidence:
        raise KeyError(f"未找到界面证据：{evidence_id}")
    image_path = config.EVIDENCE_DIR / evidence["filename"]
    if not image_path.exists():
        raise FileNotFoundError(f"界面截图文件缺失：{image_path}")
    raw = image_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    trace = []
    t0 = time.perf_counter()
    trace.append(
        _step(
            1,
            "感知",
            "load_evidence",
            "加载目标软件界面并固定证据",
            {"evidence_id": evidence_id, "filename": evidence["filename"]},
            {"sha256": digest, "bytes": len(raw), "figure": evidence["figure"], "pdf_page": evidence["pdf_page"]},
            t0,
        )
    )

    mode = "offline_replay"
    model_name = "离线回放标注（人工核对）"
    fallback_reason = None
    use_offline = force_offline or config.PROVIDER != "huawei_maas"
    if not use_offline:
        t1 = time.perf_counter()
        try:
            analysis, model_name = llm.analyze_with_huawei(image_path)
            analysis = _normalize(analysis)
            mode = "huawei_maas"
            trace.append(
                _step(
                    2,
                    "感知",
                    "huawei_maas_vision",
                    "调用华为云多模态模型识别功能、控件与数据集",
                    {"model": model_name, "image": evidence["filename"]},
                    {"screen_type": analysis.get("screen_type"), "confidence": analysis.get("confidence"), "dataset_count": len(analysis.get("datasets", []))},
                    t1,
                )
            )
        except Exception as exc:  # 回退仅适用于已登记截图；保留真实失败原因
            fallback_reason = str(exc)[:300]
            analysis = get_fixture(evidence_id)
            mode = "offline_replay_fallback"
            model_name = "离线回放标注（华为云调用失败后的回退）"
            trace.append(
                _step(
                    2,
                    "感知",
                    "huawei_maas_vision",
                    "华为云模型调用未成功，回退到已核对标注",
                    {"model": config.HUAWEI_MAAS_MODEL, "image": evidence["filename"]},
                    {"error": fallback_reason, "fallback": "offline_replay"},
                    t1,
                )
            )
    else:
        t1 = time.perf_counter()
        analysis = get_fixture(evidence_id)
        trace.append(
            _step(
                2,
                "感知",
                "offline_annotated_replay",
                "回放与截图逐项核对的结构化标注",
                {"evidence_id": evidence_id, "note": "无模型密钥时的可复现演示模式"},
                {"screen_type": analysis.get("screen_type"), "confidence": analysis.get("confidence"), "dataset_count": len(analysis.get("datasets", []))},
                t1,
            )
        )

    analysis = _normalize(analysis)
    analysis["_meta"] = {
        "evidence_id": evidence_id,
        "figure": evidence["figure"],
        "pdf_page": evidence["pdf_page"],
        "source_url": evidence["source_url"],
        "license": evidence["license"],
        "analysis_mode": mode,
        "model": model_name,
        "generated_at": now_iso(),
        "fallback_reason": fallback_reason,
    }

    t2 = time.perf_counter()
    inserted = 0
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM observations WHERE evidence_id = ? AND source_kind = ?",
            (evidence_id, SOURCE_SCREEN),
        )
    if analysis.get("screen_type") == "monitoring_data_table" and isinstance(analysis.get("extracted_records"), list):
        rows = [r for r in analysis["extracted_records"] if isinstance(r, dict) and {"point_id", "observed_at", "x", "y", "z"} <= set(r)]
        inserted = insert_screenshot_observations(db, evidence_id, rows, analysis.get("confidence"))
    trace.append(
        _step(
            3,
            "感知",
            "persist_structured_records",
            "校验并保存结构化监测记录",
            {"screen_type": analysis.get("screen_type"), "record_count": len(analysis.get("extracted_records", []))},
            {
                "normalized_observations_inserted": inserted,
                "rule": "缺少单位的字段保留 NULL 并标记 unit_missing" if inserted else "该界面没有可直接数值化的表格行，仅保存功能与数据集分析",
            },
            t2,
        )
    )

    now = now_iso()
    db.execute(
        "UPDATE evidence SET status='analyzed', analysis_json=?, analysis_mode=?, analyzed_at=?, sha256=? WHERE id=?",
        (dumps(analysis), mode, now, digest, evidence_id),
    )
    run_id = db.insert(
        "agent_runs",
        {
            "kind": "interface_analysis",
            "title": f"看懂界面 · {evidence['short_title']}",
            "as_of": None,
            "zone": None,
            "goal": f"分析 {evidence['figure']} 的功能、界面区域、数据集及可采集字段",
            "provider": mode,
            "rule_version": None,
            "risk_level": None,
            "status": "done",
            "result_json": dumps({"evidence_id": evidence_id, "screen_type": analysis["screen_type"], "inserted": inserted}),
            "trace_json": dumps(trace),
            "created_at": now,
        },
    )
    return {"run_id": run_id, "evidence_id": evidence_id, "analysis": analysis, "inserted": inserted}


def analyze_all(db: Database, force_offline: bool = False) -> list[dict]:
    results = []
    for meta in db.query("SELECT id FROM evidence ORDER BY CASE id WHEN 'fig09' THEN 1 WHEN 'fig12' THEN 2 WHEN 'fig13' THEN 3 ELSE 4 END"):
        results.append(analyze_evidence(db, meta["id"], force_offline=force_offline))
    return results
