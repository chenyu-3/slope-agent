from __future__ import annotations

from .domain import ALERT_LEVELS, LEVEL_META, level_rank, max_level


def _level_from_threshold(value: float | None, thresholds: dict) -> str:
    level = "none"
    if value is None:
        return level
    for candidate in ALERT_LEVELS:  # 由低到高
        threshold = thresholds.get(candidate)
        if threshold is not None and value >= float(threshold):
            level = candidate
    return level


def _consecutive_at_least(raw_levels: list[str], minimum_level: str) -> int:
    count = 0
    min_rank = level_rank(minimum_level)
    for level in reversed(raw_levels):
        if level_rank(level) >= min_rank:
            count += 1
        else:
            break
    return count


def _downgrade(level: str) -> str:
    idx = ALERT_LEVELS.index(level) if level in ALERT_LEVELS else 0
    return ALERT_LEVELS[idx - 1] if idx > 0 else "none"


def assess_point(snapshot: dict, rules: dict) -> dict:
    """对一个测点截至当前时刻的完整序列应用可配置规则。"""
    series = snapshot.get("series", [])
    if not series:
        return {"point_id": snapshot.get("point_id"), "level": "none", "raw_level": "none", "triggers": []}

    cumulative_thresholds = rules["cumulative_thresholds_mm"]
    rate_thresholds = rules["rate_thresholds_mm_per_day"]
    raw_levels = []
    level_details = []
    for point in series:
        cum_level = _level_from_threshold(point["value"], cumulative_thresholds)
        rate_level = _level_from_threshold(point["rate"], rate_thresholds)
        raw = max_level(cum_level, rate_level)
        raw_levels.append(raw)
        level_details.append({"at": point["observed_at"], "cumulative": cum_level, "rate": rate_level, "combined": raw})

    raw_level = raw_levels[-1]
    persistence = rules.get("persistence", {})
    min_consecutive = int(persistence.get("min_consecutive", 1)) if persistence.get("enabled") else 1
    consecutive_counts = {lv: _consecutive_at_least(raw_levels, lv) for lv in ALERT_LEVELS}

    eligible = "none"
    if not persistence.get("enabled"):
        eligible = raw_level
    else:
        for candidate in reversed(ALERT_LEVELS):
            if consecutive_counts[candidate] >= min_consecutive:
                eligible = candidate
                break

    latest = series[-1]
    # 触发依据针对“当前生效等级”列出相应阈值；原始越限事实也保留。
    triggers = []
    if eligible != "none":
        cum_threshold = cumulative_thresholds.get(eligible)
        if cum_threshold is not None and latest["value"] >= float(cum_threshold):
            triggers.append(
                {
                    "metric": "cumulative_displacement_mm",
                    "label": "累计位移",
                    "value": latest["value"],
                    "unit": "mm",
                    "op": ">=",
                    "threshold": float(cum_threshold),
                    "level": eligible,
                    "evidence_observation_id": latest.get("id"),
                }
            )
        rate_threshold = rate_thresholds.get(eligible)
        if rate_threshold is not None and latest.get("rate") is not None and latest["rate"] >= float(rate_threshold):
            triggers.append(
                {
                    "metric": "displacement_rate_mm_per_day",
                    "label": "最近一次日增量",
                    "value": latest["rate"],
                    "unit": "mm/d",
                    "op": ">=",
                    "threshold": float(rate_threshold),
                    "level": eligible,
                    "evidence_observation_id": latest.get("id"),
                }
            )

    return {
        "point_id": snapshot["point_id"],
        "point_name": snapshot["point_name"],
        "zone": snapshot["zone"],
        "sensor_type": snapshot["sensor_type"],
        "latest_value": snapshot["latest_value"],
        "last_delta": snapshot["last_delta"],
        "last_rate": snapshot["last_rate"],
        "regression_rate_recent": snapshot["regression_rate_recent"],
        "quality_status": snapshot["quality_status"],
        "quality_issues": snapshot.get("quality_issues", []),
        "raw_level": raw_level,
        "level": eligible,
        "persistence_passed": raw_level == eligible,
        "min_consecutive": min_consecutive,
        "consecutive_counts": consecutive_counts,
        "raw_levels_tail": raw_levels[-5:],
        "level_details_tail": level_details[-5:],
        "triggers": triggers,
        "evidence_observation_ids": [
            p.get("id") for p in series[-max(2, min(len(series), min_consecutive + 1)) :] if p.get("id") is not None
        ],
        "corroborated_by": [],
        "downgraded_reasons": [],
    }


def assess_zone(snapshots: list[dict], zone: str, rules: dict) -> dict:
    """对一个坡面区域所有测点应用持续性、多源印证并汇总到区域等级。"""
    zone_snapshots = [s for s in snapshots if s.get("zone") == zone and s.get("series")]
    point_results = [assess_point(s, rules) for s in zone_snapshots]

    corroboration = rules.get("corroboration", {})
    if corroboration.get("enabled"):
        applies_to = set(corroboration.get("applies_to", ["orange", "red"]))
        support_min = corroboration.get("supporting_min_level", "yellow")
        required = int(corroboration.get("min_supporting_other_points", 1))
        require_diff = bool(corroboration.get("require_different_sensor_type", True))
        original_levels = {p["point_id"]: p["level"] for p in point_results}
        for point in point_results:
            if point["level"] not in applies_to:
                continue
            supporters = []
            for other in point_results:
                if other["point_id"] == point["point_id"]:
                    continue
                if level_rank(original_levels.get(other["point_id"], "none")) < level_rank(support_min):
                    continue
                if require_diff and other["sensor_type"] == point["sensor_type"]:
                    continue
                supporters.append(other["point_id"])
            if len(supporters) < required:
                old_level = point["level"]
                point["level"] = _downgrade(old_level)
                point["downgraded_reasons"].append(
                    f"缺少同区域、不同传感器类型的多源印证；{LEVEL_META[old_level]['short']}降为{LEVEL_META[point['level']]['short']}。"
                )
                point["corroborated_by"] = []
            else:
                point["corroborated_by"] = supporters

    zone_level = "none"
    for point in point_results:
        zone_level = max_level(zone_level, point["level"])
    sorted_points = sorted(
        point_results,
        key=lambda p: (-level_rank(p["level"]), -level_rank(p.get("raw_level", "none")), p["point_id"]),
    )
    return {
        "zone": zone,
        "level": zone_level,
        "level_label": LEVEL_META[zone_level]["label"],
        "points": sorted_points,
        "top_points": [p for p in sorted_points if p["level"] == zone_level and zone_level != "none"],
        "rule_version": rules.get("version"),
        "rule_name": rules.get("name"),
        "disclaimer": rules.get("disclaimer"),
    }


def rule_diff_summary(old: dict, new: dict) -> list[dict]:
    """列出两个规则版本的关键差异，供界面和审批人审阅。"""
    changes = []
    if old.get("persistence", {}).get("enabled") != new.get("persistence", {}).get("enabled") or old.get("persistence", {}).get("min_consecutive") != new.get("persistence", {}).get("min_consecutive"):
        changes.append(
            {
                "field": "persistence",
                "old": old.get("persistence"),
                "new": new.get("persistence"),
                "text": "新增越限持续性要求：同一测点须连续至少2个观测窗口达到相应等级阈值。",
            }
        )
    if old.get("corroboration", {}).get("enabled") != new.get("corroboration", {}).get("enabled"):
        changes.append(
            {
                "field": "corroboration",
                "old": old.get("corroboration"),
                "new": new.get("corroboration"),
                "text": "新增多源印证门槛：橙色/红色预警至少需要同区域另一类传感器达到黄色及以上。",
            }
        )
    return changes
