from __future__ import annotations

import copy

from . import rules as rule_engine
from .db import Database
from .domain import ALERT_LEVELS, BENCHMARK_SCENARIOS, LEVEL_META, level_rank
from .store import get_snapshots


def build_candidate(active_rules: dict, next_version: str) -> dict:
    """根据“单点瞬时跳变导致误报”的反馈，生成可审计的候选规则 v2。"""
    candidate = copy.deepcopy(active_rules)
    candidate["version"] = next_version
    candidate["name"] = "边坡位移分级预警规则（反馈增强版·教学演示）"
    candidate["persistence"] = {"enabled": True, "min_consecutive": max(2, int(active_rules.get("persistence", {}).get("min_consecutive", 1)))}
    corr = candidate.get("corroboration", {})
    corr.update(
        {
            "enabled": True,
            "applies_to": ["orange", "red"],
            "supporting_min_level": "yellow",
            "min_supporting_other_points": 1,
            "require_different_sensor_type": True,
        }
    )
    candidate["corroboration"] = corr
    candidate["change_note"] = (
        "根据人工反馈“单点瞬时跳变导致误报”增强规则：提高持续性要求，并对橙/红等级要求同区域不同传感器类型印证。"
    )
    return candidate


def evaluate_rule(db: Database, rules: dict) -> dict:
    """在固定的教学回放场景上评测一个规则版本；只用于原型内部前后对照。"""
    details = []
    tp = fp = tn = fn = 0
    for scenario in BENCHMARK_SCENARIOS:
        snapshots = get_snapshots(db, scenario["as_of"], rules)
        zone_result = rule_engine.assess_zone(snapshots, scenario["zone"], rules)
        predicted_hazard = zone_result["level"] in ALERT_LEVELS
        expected = bool(scenario["expected_hazard"])
        if predicted_hazard and expected:
            tp += 1
        elif predicted_hazard and not expected:
            fp += 1
        elif not predicted_hazard and expected:
            fn += 1
        else:
            tn += 1
        dq_issues = [
            issue
            for snap in snapshots
            if snap.get("zone") == scenario["zone"]
            for issue in snap.get("quality_issues", [])
        ]
        predicted_dq = bool(dq_issues)
        details.append(
            {
                "id": scenario["id"],
                "title": scenario["title"],
                "zone": scenario["zone"],
                "as_of": scenario["as_of"],
                "expected_hazard": expected,
                "expected_data_quality_issue": scenario["expected_data_quality_issue"],
                "predicted_level": zone_result["level"],
                "predicted_level_label": LEVEL_META[zone_result["level"]]["label"],
                "predicted_hazard": predicted_hazard,
                "predicted_data_quality_issue": predicted_dq,
                "correct": predicted_hazard == expected,
                "data_quality_correct": predicted_dq == scenario["expected_data_quality_issue"],
                "top_points": [
                    {"point_id": p["point_id"], "level": p["level"], "raw_level": p["raw_level"]}
                    for p in zone_result["points"]
                    if level_rank(p["level"]) > 0 or level_rank(p.get("raw_level", "none")) > 0
                ],
                "dq_messages": [i["message"] for i in dq_issues],
                "note": scenario["description"],
            }
        )
    total = tp + fp + tn + fn
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    accuracy = (tp + tn) / total if total else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "rule_version": rules.get("version"),
        "scenario_count": total,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "accuracy": round(accuracy, 3),
        "false_positive_rate": round(fpr, 3),
        "details": details,
        "note": "仅含3个教学回放场景的小样本评测，用于展示反馈前后变化，不代表真实矿山泛化性能。",
    }


def compare_backtests(db: Database, base_rules: dict, candidate_rules: dict) -> dict:
    baseline = evaluate_rule(db, base_rules)
    candidate = evaluate_rule(db, candidate_rules)
    return {
        "baseline": baseline,
        "candidate": candidate,
        "delta": {
            "false_positives": candidate["fp"] - baseline["fp"],
            "accuracy": round(candidate["accuracy"] - baseline["accuracy"], 3),
            "f1": round(candidate["f1"] - baseline["f1"], 3),
            "true_positives": candidate["tp"] - baseline["tp"],
        },
    }
