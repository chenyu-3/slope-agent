from __future__ import annotations

from .catalog import DISCLAIMER


LEVELS = ["none", "blue", "yellow", "orange", "red"]
ALERT_LEVELS = ["blue", "yellow", "orange", "red"]

LEVEL_META = {
    "none": {"label": "未达预警阈值", "short": "正常", "color": "#64748b", "rank": 0},
    "blue": {"label": "蓝色预警 · 关注", "short": "蓝色", "color": "#3b82f6", "rank": 1},
    "yellow": {"label": "黄色预警 · 注意", "short": "黄色", "color": "#eab308", "rank": 2},
    "orange": {"label": "橙色预警 · 警示", "short": "橙色", "color": "#f97316", "rank": 3},
    "red": {"label": "红色预警 · 警报", "short": "红色", "color": "#ef4444", "rank": 4},
}


def level_rank(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else 0


def max_level(a: str, b: str) -> str:
    return a if level_rank(a) >= level_rank(b) else b


SOURCE_SIM = "simulated_replay"
SOURCE_SCREEN = "screenshot_extraction"
SOURCE_LOCAL = "local_image_ocr"


SIM_POINTS = [
    {
        "point_id": "GNSS-01",
        "point_name": "东帮 GNSS-01",
        "zone": "东帮示范坡面",
        "sensor_type": "GNSS 地表位移",
        "metric": "cumulative_displacement_mm",
        "unit": "mm",
        "role": "主监测点",
        "description": "地表位移持续加速，同区深部测斜出现同步响应。",
    },
    {
        "point_id": "INC-01",
        "point_name": "东帮深部测斜 INC-01",
        "zone": "东帮示范坡面",
        "sensor_type": "深部测斜仪",
        "metric": "cumulative_displacement_mm",
        "unit": "mm",
        "role": "主监测点",
        "description": "与 GNSS-01 同坡面的深部位移测点，用于地表—深部印证。",
    },
    {
        "point_id": "GNSS-03",
        "point_name": "东帮 GNSS-03",
        "zone": "东帮示范坡面",
        "sensor_type": "GNSS 地表位移",
        "metric": "cumulative_displacement_mm",
        "unit": "mm",
        "role": "辅助监测点",
        "description": "12 月 9 日出现一次瞬时跳变，随后恢复基线，用于演示误报与反馈优化。",
    },
    {
        "point_id": "GNSS-02",
        "point_name": "北帮基准 GNSS-02",
        "zone": "北帮稳定基准区",
        "sensor_type": "GNSS 地表位移",
        "metric": "cumulative_displacement_mm",
        "unit": "mm",
        "role": "对照点",
        "description": "稳定对照测点，用于排除区域性共同变化。",
    },
    {
        "point_id": "INC-02",
        "point_name": "北帮基准深部测斜 INC-02",
        "zone": "北帮稳定基准区",
        "sensor_type": "深部测斜仪",
        "metric": "cumulative_displacement_mm",
        "unit": "mm",
        "role": "对照点",
        "description": "稳定基准区的深部对照测点。",
    },
]

# 19 个逐日仿真观测窗口：2026-12-01 08:00 至 2026-12-19 08:00（+08:00）。
_VALUES = {
    "GNSS-01": [10.0, 10.1, 10.2, 10.4, 10.7, 11.0, 11.4, 11.9, 12.6, 13.5, 14.7, 16.3, 18.5, 21.5, 25.2, 30.3, 36.0, 42.0, 49.0],
    "INC-01": [8.0, 8.1, 8.2, 8.4, 8.6, 8.9, 9.2, 9.6, 10.0, 10.5, 11.1, 11.8, 12.6, 13.6, 14.8, 17.0, 21.5, 31.0, 35.0],
    "GNSS-03": [13.8, 13.9, 13.7, 13.8, 14.0, 13.9, 14.1, 14.0, 25.4, 14.3, 14.1, 14.2, 14.0, 13.9, 14.2, 14.1, 14.3, 14.0, 14.2],
    "GNSS-02": [9.0, 9.1, 9.0, 9.2, 9.1, 9.3, 9.2, 9.4, 9.3, 9.2, 9.4, 9.3, 9.5, 9.4, 9.3, 9.5, 9.4, 9.6, 9.5],
    "INC-02": [5.0, 5.1, 5.0, 5.1, 5.1, 5.2, 5.1, 5.2, 5.2, 5.3, 5.2, 5.3, 5.3, 5.4, 5.3, 5.4, 5.4, 5.5, 5.4],
}

SIM_DATES = [f"2026-12-{day:02d}T08:00:00+08:00" for day in range(1, 20)]

SPIKE_AS_OF = "2026-12-09T08:00:00+08:00"
FINAL_AS_OF = "2026-12-19T08:00:00+08:00"
EAST_ZONE = "东帮示范坡面"
CONTROL_ZONE = "北帮稳定基准区"


def simulated_rows() -> list[dict]:
    rows: list[dict] = []
    points = {p["point_id"]: p for p in SIM_POINTS}
    for point_id, values in _VALUES.items():
        assert len(values) == len(SIM_DATES), point_id
        point = points[point_id]
        for date, value in zip(SIM_DATES, values):
            rows.append(
                {
                    "point_id": point_id,
                    "point_name": point["point_name"],
                    "zone": point["zone"],
                    "sensor_type": point["sensor_type"],
                    "metric": point["metric"],
                    "value": float(value),
                    "unit": point["unit"],
                    "observed_at": date,
                    "source_kind": SOURCE_SIM,
                    "evidence_id": None,
                    "confidence": None,
                    "quality_flag": "simulated_replay",
                }
            )
    return rows


def default_rules_v1() -> dict:
    return {
        "name": "边坡位移分级预警规则（教学演示版）",
        "version": "v1",
        "disclaimer": DISCLAIMER,
        "levels": ALERT_LEVELS,
        "cumulative_thresholds_mm": {"blue": 20.0, "yellow": 30.0, "orange": 40.0, "red": 50.0},
        "rate_thresholds_mm_per_day": {"blue": 4.0, "yellow": 8.5, "orange": 13.0, "red": 17.5},
        "persistence": {"enabled": False, "min_consecutive": 1},
        "corroboration": {
            "enabled": False,
            "applies_to": ["orange", "red"],
            "supporting_min_level": "yellow",
            "min_supporting_other_points": 1,
            "require_different_sensor_type": True,
        },
        "data_quality": {"jump_threshold_mm": 8.0, "jump_ratio_to_baseline": 3.0},
        "change_note": "初始规则：单次观测的累计位移或最近一次日增量越限即触发对应等级。",
    }


BENCHMARK_SCENARIOS = [
    {
        "id": "stable_control",
        "title": "稳定基准区",
        "zone": CONTROL_ZONE,
        "as_of": FINAL_AS_OF,
        "expected_hazard": False,
        "expected_data_quality_issue": False,
        "description": "对照测点只有小幅波动，不应产生任何等级预警。",
    },
    {
        "id": "multi_source_anomaly",
        "title": "多源加速变形",
        "zone": EAST_ZONE,
        "as_of": FINAL_AS_OF,
        "expected_hazard": True,
        "expected_data_quality_issue": False,
        "description": "GNSS-01 持续加速并达到橙色阈值，深部测斜 INC-01 同步达到黄色阈值。",
    },
    {
        "id": "single_sensor_spike",
        "title": "单点瞬时跳变",
        "zone": EAST_ZONE,
        "as_of": SPIKE_AS_OF,
        "expected_hazard": False,
        "expected_data_quality_issue": True,
        "description": "GNSS-03 单次读数突跳后恢复，其他测点与深部数据均不支持；应核查数据质量而不是发布灾害预警。",
    },
]


FEEDBACK_OUTCOMES = {
    "confirmed": {"label": "提醒得对：确实有异常，已经处理", "short": "提醒得对"},
    "false_positive": {"label": "误报了：只是一次读数跳动或干扰", "short": "误报了"},
    "sensor_fault": {"label": "设备异常：传感器或通信出了问题", "short": "设备有问题"},
    "duplicate": {"label": "重复提醒：同一件事已经报过", "short": "重复提醒"},
}
