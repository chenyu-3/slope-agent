from __future__ import annotations

from collections import defaultdict

from . import analytics
from .db import Database, dumps, loads, now_iso
from .domain import SIM_POINTS, SOURCE_LOCAL, SOURCE_SCREEN, SOURCE_SIM


def seed_baseline_rule(db: Database) -> None:
    """只确保存在默认预警标准 v1；不写入任何示例测点或观测数据。"""
    from .domain import default_rules_v1

    if not db.one("SELECT id FROM rule_versions WHERE version = 'v1'"):
        rules = default_rules_v1()
        db.insert(
            "rule_versions",
            {
                "version": "v1",
                "status": "active",
                "rules_json": dumps(rules),
                "note": "默认预警标准；阈值是教学参数，不是矿山正式规定。",
                "created_at": now_iso(),
                "activated_at": now_iso(),
            },
        )


def seed_demo_reference_data(db: Database) -> None:
    """仅供自动化测试/离线研究夹具使用：写入示例测点与教学仿真时序。运行中的项目不调用。"""
    for point in SIM_POINTS:
        db.execute(
            """
            INSERT OR IGNORE INTO points
            (point_id, point_name, zone, sensor_type, metric, unit, role, description)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                point["point_id"],
                point["point_name"],
                point["zone"],
                point["sensor_type"],
                point["metric"],
                point["unit"],
                point["role"],
                point["description"],
            ),
        )

    seed_baseline_rule(db)

    from .domain import simulated_rows

    rows = simulated_rows()
    if rows and db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind = ?", (SOURCE_SIM,)) == 0:
        created = now_iso()
        with db.connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO observations
                (point_id, point_name, zone, sensor_type, metric, value, unit, observed_at,
                 source_kind, evidence_id, confidence, quality_flag, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["point_id"],
                        r["point_name"],
                        r["zone"],
                        r["sensor_type"],
                        r["metric"],
                        r["value"],
                        r["unit"],
                        r["observed_at"],
                        r["source_kind"],
                        r["evidence_id"],
                        r["confidence"],
                        r["quality_flag"],
                        created,
                    )
                    for r in rows
                ],
            )


def get_active_rule(db: Database) -> dict:
    row = db.one("SELECT rules_json FROM rule_versions WHERE status = 'active' ORDER BY id DESC LIMIT 1")
    if not row:
        raise RuntimeError("没有生效的规则版本")
    return loads(row["rules_json"], {})


def get_snapshots(
    db: Database,
    as_of: str,
    rules: dict,
    *,
    metric: str = "cumulative_displacement_mm",
    source_kind: str = SOURCE_SIM,
) -> list[dict]:
    rows = db.query(
        """
        SELECT * FROM observations
        WHERE source_kind = ? AND metric = ? AND observed_at <= ?
        ORDER BY point_id, observed_at
        """,
        (source_kind, metric, as_of),
    )
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row["point_id"]].append(row)
    snapshots = [analytics.analyze_series(group, rules) for group in grouped.values()]
    order = {p["point_id"]: idx for idx, p in enumerate(SIM_POINTS)}
    snapshots.sort(key=lambda s: (order.get(s["point_id"], 999), s["point_id"]))
    return snapshots


def get_local_dates(db: Database) -> list[str]:
    """已确认识图读数中，累计位移出现过的观测时刻。"""
    rows = db.query(
        "SELECT DISTINCT observed_at FROM observations WHERE source_kind=? AND metric='cumulative_displacement_mm' ORDER BY observed_at",
        (SOURCE_LOCAL,),
    )
    return [r["observed_at"] for r in rows]


def get_local_snapshots(db: Database, rules: dict, as_of: str | None = None) -> list[dict]:
    """按测点聚合人工确认的本机/大模型识图累计位移读数，复用确定性趋势分析。

    只有 cumulative_displacement_mm 能形成位移趋势；其它已确认指标仍在数据台账中。
    """
    sql = "SELECT * FROM observations WHERE source_kind=? AND metric='cumulative_displacement_mm'"
    params: list = [SOURCE_LOCAL]
    if as_of:
        sql += " AND observed_at <= ?"
        params.append(as_of)
    sql += " ORDER BY point_id, observed_at, id"
    rows = db.query(sql, params)
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row["point_id"]].append(row)
    snapshots = []
    for point_id in sorted(grouped):
        snapshot = analytics.analyze_series(grouped[point_id], rules)
        snapshot["source_kind"] = SOURCE_LOCAL
        snapshot["role"] = "截图确认测点"
        snapshot["zone"] = "截图识图确认"
        snapshots.append(snapshot)
    return snapshots


def insert_screenshot_observations(db: Database, evidence_id: str, rows: list[dict], confidence: float | None) -> int:
    """把 Fig.9 表格抽取结果规范化成时序观测。单位缺失时保留 NULL 并标记。"""
    created = now_iso()
    inserted = 0
    with db.connect() as conn:
        for row in rows:
            for axis in ("x", "y", "z"):
                if axis not in row:
                    continue
                metric = f"raw_monitor_{axis}"
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO observations
                    (point_id, point_name, zone, sensor_type, metric, value, unit, observed_at,
                     source_kind, evidence_id, confidence, quality_flag, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["point_id"],
                        row["point_name"],
                        "论文界面示例测点",
                        "GNSS 原始三轴监测值",
                        metric,
                        float(row[axis]),
                        None,
                        row["observed_at"],
                        SOURCE_SCREEN,
                        evidence_id,
                        confidence,
                        "unit_missing",
                        created,
                    ),
                )
                inserted += cur.rowcount
    return inserted
