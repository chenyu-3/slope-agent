from __future__ import annotations

from datetime import datetime
from statistics import median
from typing import Any


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _round(value: float | None, digits: int = 3) -> float | None:
    return None if value is None else round(float(value), digits)


def enrich_series(rows: list[dict]) -> list[dict]:
    """按观测时间排序，并计算每个时刻相对上一时刻的日变化率。"""
    ordered = sorted(rows, key=lambda r: _dt(r["observed_at"]))
    points: list[dict] = []
    for idx, row in enumerate(ordered):
        value = float(row["value"])
        rate = None
        delta = None
        dt_days = None
        if idx > 0:
            prev = ordered[idx - 1]
            dt_days = (_dt(row["observed_at"]) - _dt(prev["observed_at"])).total_seconds() / 86400.0
            if dt_days > 0:
                delta = value - float(prev["value"])
                rate = delta / dt_days
        points.append(
            {
                "id": row.get("id"),
                "observed_at": row["observed_at"],
                "value": value,
                "delta": _round(delta),
                "rate": _round(rate),
                "elapsed_days": _round(dt_days),
                "quality_flag": row.get("quality_flag", "ok"),
            }
        )
    return points


def _regression_rate(values: list[float], timestamps: list[str], window: int = 4) -> float | None:
    """最近若干点的最小二乘斜率，作为对末次差分的稳健补充。"""
    if len(values) < 2:
        return None
    y = values[-window:]
    t = [_dt(v) for v in timestamps[-window:]]
    x = [(v - t[0]).total_seconds() / 86400.0 for v in t]
    n = len(x)
    mean_x = sum(x) / n
    mean_y = sum(y) / n
    denom = sum((v - mean_x) ** 2 for v in x)
    if denom == 0:
        return None
    return sum((x[i] - mean_x) * (y[i] - mean_y) for i in range(n)) / denom


def analyze_series(rows: list[dict], rules: dict | None = None) -> dict:
    """确定性的趋势与数据质量特征计算，不让大模型心算或编造数值。"""
    if not rows:
        return {"n": 0, "series": [], "quality_issues": []}
    enriched = enrich_series(rows)
    first_row = sorted(rows, key=lambda r: _dt(r["observed_at"]))[0]
    values = [p["value"] for p in enriched]
    rates = [p["rate"] for p in enriched]
    latest = enriched[-1]
    previous = enriched[-2] if len(enriched) > 1 else None
    deltas = [p["delta"] for p in enriched[1:] if p["delta"] is not None]
    abs_changes = [abs(v) for v in deltas]
    prior_abs = abs_changes[:-1] if len(abs_changes) > 1 else abs_changes
    baseline = float(median(prior_abs)) if prior_abs else 0.0
    recent_reg = _regression_rate(values, [p["observed_at"] for p in enriched], window=4)
    rate_change = None
    prior_rates = [r for r in rates[:-1] if r is not None]
    if latest["rate"] is not None and prior_rates:
        rate_change = latest["rate"] - prior_rates[-1]

    # 数据质量：只看最近一次变化是否显著大于此前典型波动，不把持续缓慢加速当作噪声。
    dq = (rules or {}).get("data_quality", {})
    jump_threshold = float(dq.get("jump_threshold_mm", 8.0))
    jump_ratio = float(dq.get("jump_ratio_to_baseline", 3.0))
    issues: list[dict[str, Any]] = []
    if len(enriched) >= 4 and latest["delta"] is not None:
        abs_delta = abs(latest["delta"])
        if abs_delta >= jump_threshold and abs_delta > jump_ratio * max(baseline, 0.01):
            direction = "上升" if latest["delta"] > 0 else "下降"
            issues.append(
                {
                    "type": "single_point_jump",
                    "severity": "warning",
                    "point_id": first_row["point_id"],
                    "title": "一次读数突然变化",
                    "message": (
                        f"最新这次读数{direction}了 {abs_delta:.1f} mm，比之前平常的波动（{baseline:.2f} mm）"
                        f"大了约 {abs_delta / max(baseline, 0.01):.0f} 倍。看起来不像真实的边坡变化，"
                        "更像传感器或通信突然抖了一下。建议先检查设备，等下一次读数再确认。"
                    ),
                    "observed_at": latest["observed_at"],
                    "last_delta_mm": _round(latest["delta"]),
                    "baseline_abs_change_mm": _round(baseline),
                    "evidence_observation_ids": [p["id"] for p in enriched[-2:]],
                }
            )

    # 缺测检查：以已有相邻间隔的中位数作为预期节律。
    timestamps = [_dt(p["observed_at"]) for p in enriched]
    gaps = [(timestamps[i] - timestamps[i - 1]).total_seconds() / 86400.0 for i in range(1, len(timestamps))]
    expected_gap = float(median(gaps)) if gaps else None
    missing_gap_count = 0
    if expected_gap and expected_gap > 0:
        missing_gap_count = sum(1 for g in gaps if g > 1.5 * expected_gap + 1e-9)

    return {
        "point_id": first_row.get("point_id"),
        "point_name": first_row.get("point_name"),
        "zone": first_row.get("zone"),
        "sensor_type": first_row.get("sensor_type"),
        "metric": first_row.get("metric"),
        "unit": first_row.get("unit"),
        "n": len(enriched),
        "start": enriched[0]["observed_at"],
        "end": latest["observed_at"],
        "latest_value": _round(latest["value"]),
        "previous_value": _round(previous["value"]) if previous else None,
        "last_delta": _round(latest["delta"]),
        "last_rate": _round(latest["rate"]),
        "regression_rate_recent": _round(recent_reg),
        "rate_change": _round(rate_change),
        "expected_interval_days": _round(expected_gap),
        "missing_gap_count": missing_gap_count,
        "quality_status": "suspect_jump" if issues else "ok",
        "quality_issues": issues,
        "series": enriched,
    }


def build_comparison(snapshots: list[dict], target_zone: str, control_zone: str = "北帮稳定基准区") -> dict:
    """生成跨测点、跨传感器与目标区/对照区比较表。"""
    target = [s for s in snapshots if s.get("zone") == target_zone and s.get("last_rate") is not None]
    control = [s for s in snapshots if s.get("zone") == control_zone and s.get("last_rate") is not None]
    target_mean = sum(s["last_rate"] for s in target) / len(target) if target else None
    control_mean = sum(s["last_rate"] for s in control) / len(control) if control else None
    control_latest_mean = sum(s["latest_value"] for s in control) / len(control) if control else None
    target_latest_mean = sum(s["latest_value"] for s in target) / len(target) if target else None
    rows = []
    for snap in snapshots:
        rows.append(
            {
                "point_id": snap["point_id"],
                "point_name": snap["point_name"],
                "zone": snap["zone"],
                "sensor_type": snap["sensor_type"],
                "latest_value": snap["latest_value"],
                "last_delta": snap["last_delta"],
                "last_rate": snap["last_rate"],
                "regression_rate_recent": snap["regression_rate_recent"],
                "quality_status": snap["quality_status"],
            }
        )
    return {
        "target_zone": target_zone,
        "control_zone": control_zone,
        "rows": rows,
        "target_mean_rate": _round(target_mean),
        "control_mean_rate": _round(control_mean),
        "rate_difference": _round(target_mean - control_mean) if target_mean is not None and control_mean is not None else None,
        "target_mean_latest_mm": _round(target_latest_mean),
        "control_mean_latest_mm": _round(control_latest_mean),
        "interpretation": (
            f"目标区域最近一天平均变化 {target_mean:.2f} mm，稳定对照区 {control_mean:.2f} mm，"
            f"两者相差 {target_mean - control_mean:+.2f} mm。这只是数值对比，是否提醒由预警标准决定。"
            if target_mean is not None and control_mean is not None
            else "目前没有足够的数据做比较。"
        ),
    }
