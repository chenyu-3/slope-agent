from __future__ import annotations

import copy
import time
from datetime import datetime

from . import analytics, config, llm, optimizer
from . import rules as rule_engine
from .db import Database, dumps, loads, now_iso
from .domain import (
    ALERT_LEVELS,
    CONTROL_ZONE,
    FEEDBACK_OUTCOMES,
    FINAL_AS_OF,
    LEVEL_META,
    SOURCE_LOCAL,
    level_rank,
)
from .store import get_active_rule, get_local_dates, get_local_snapshots, get_snapshots


class AgentError(RuntimeError):
    pass


class NotFound(AgentError):
    pass


class Conflict(AgentError):
    pass


def _trace_step(seq: int, phase: str, tool: str, title: str, tool_input: dict, output: dict, started: float) -> dict:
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


def _fmt_time(iso: str) -> str:
    dt = datetime.fromisoformat(iso)
    return dt.strftime("%Y-%m-%d %H:%M")


def _template_summary(zone_result: dict, comparison: dict, snapshots: list[dict]) -> tuple[str, list[str], str]:
    """离线/回退模式：用值班人员看得懂的话复述规则结果，不引入任何新数值。"""
    level = zone_result["level"]
    zone = zone_result["zone"]
    as_of = max((p["end"] for p in snapshots if p.get("end")), default="")
    when = _fmt_time(as_of) if as_of else "当前时间"
    points = zone_result["points"]
    issues = [issue for s in snapshots if s.get("zone") == zone for issue in s.get("quality_issues", [])]
    status = "monitoring"
    if level in ("yellow", "orange", "red"):
        status = "awaiting_approval"
        top = zone_result["top_points"][0] if zone_result["top_points"] else points[0]
        trigger_bits = []
        for trig in top["triggers"]:
            label = "最近一天变化速度" if trig["label"] == "最近一次日增量" else trig["label"]
            unit = "mm/天" if trig["unit"] == "mm/d" else trig["unit"]
            trigger_bits.append(
                f"{label} {trig['value']} {unit}，达到{LEVEL_META[trig['level']]['short']}预警线 {trig['threshold']} {unit}"
            )
        evidence_sentence = "；".join(trigger_bits) if trigger_bits else f"最近连续 {top['min_consecutive']} 次都超过预警线"
        peers = [p for p in points if p["point_id"] != top["point_id"] and level_rank(p["level"]) >= level_rank("yellow")]
        peer_text = ""
        if peers:
            peer = peers[0]
            if top.get("corroborated_by"):
                peer_text = (
                    f" 同一片区域的{peer['sensor_type']} {peer['point_id']} 也达到{LEVEL_META[peer['level']]['short']}提醒。"
                    "地表和深部两种不同的传感器都出现异常，可以互相印证，符合橙色/红色提醒需要的条件。"
                )
            else:
                peer_text = (
                    f" 同一片区域的{peer['sensor_type']} {peer['point_id']} 也达到{LEVEL_META[peer['level']]['short']}提醒，"
                    "可以作为工作人员交叉参考；当前标准还没把“多个传感器互相印证”作为必须条件。"
                )
        summary = (
            f"截至 {when}，{zone}的最终判断是「{LEVEL_META[level]['label']}」。"
            f"{top['point_name']} 最新累计位移 {top['latest_value']} mm；{evidence_sentence}。{peer_text}"
        )
        if issues:
            summary += " 同时，读数检查还发现一个疑点：" + "；".join(i["message"] for i in issues)
        recommendations = [
            f"先核对 {top['point_id']} 的原始记录，看看设备是否在线、时间是否一致。",
            f"请地测人员到{zone}现场巡查，重点看有没有裂缝、渗水或台阶变形。",
            "按矿山已经批准的处理预案，研究是否需要限制人员、设备进入并向上级报告。本演示不会控制真实设备。",
            "加密观察，继续盯住同一区域的地表位移和深部位移是不是一起变快。",
        ]
        if issues and not top.get("corroborated_by"):
            recommendations[0] = f"先检查 {top['point_id']} 的传感器和通信，看看是不是读数突然抖了一下；目前只有这一个测点异常，复测前不要急着扩大提醒范围。"
            recommendations[1] = f"请人到{zone}快速确认一下，并等下一次记录看看异常是否还在。"
    elif issues:
        status = "data_quality_review"
        issue = issues[0]
        summary = (
            f"截至 {when}，{zone}没有达到预警线，不发布危险提醒。"
            f"但 {issue['point_id']} 有一条读数提醒值得注意：{issue['message']}"
        )
        recommendations = [
            f"检查 {issue['point_id']} 的传感器、供电和通信，核对原始记录与相邻测点。",
            "等下一次记录再复测；如果异常持续，并且其他传感器也出现异常，再按预警标准判断。",
            "保留这次原始记录和复测结果，作为设备检查记录。",
        ]
    else:
        summary = (
            f"截至 {when}，{zone}各个测点都没有达到预警线，读数平稳。"
            f"{comparison['interpretation']} 可以按原计划继续观察。"
        )
        recommendations = ["继续按原计划观察，并保留好每次记录。", "如果后面连续超过预警线，或者其他传感器也出现异常，再按标准处理。"]
        if level == "blue":
            status = "monitoring"
            summary = f"截至 {when}，{zone}只有蓝色提醒，说明需要多留意，但还不严重。{comparison['interpretation']} 建议继续观察后面的变化。"
            recommendations = ["留意后面的读数是否继续上升。", "检查设备是否在线，目前还不需要升级处理。"]
    return summary, recommendations, status

def _local_template_summary(zone_result: dict, snapshots: list[dict], active_rules: dict) -> tuple[str, list[str], str]:
    """对用户上传截图并人工确认的读数给出确定性说明，不把它们说成教学回放。"""
    level = zone_result["level"]
    zone = zone_result["zone"]
    points = zone_result["points"]
    as_of = max((p["end"] for p in snapshots if p.get("end")), default="")
    when = _fmt_time(as_of) if as_of else "当前时间"
    issues = [issue for s in snapshots if s.get("zone") == zone for issue in s.get("quality_issues", [])]
    status = "monitoring"
    if level in ("yellow", "orange", "red"):
        status = "awaiting_approval"
        top = zone_result["top_points"][0] if zone_result["top_points"] else points[0]
        bits = []
        for trig in top["triggers"]:
            label = "按读数间隔折算的日变化" if trig["label"] == "最近一次日增量" else trig["label"]
            unit = "mm/天" if trig["unit"] == "mm/d" else trig["unit"]
            bits.append(f"{label} {trig['value']} {unit}，达到{LEVEL_META[trig['level']]['short']}预警线 {trig['threshold']} {unit}")
        evidence_sentence = "；".join(bits) if bits else f"最近连续 {top['min_consecutive']} 次都超过预警线"
        summary = (
            f"截至 {when}，基于你上传并人工确认的截图读数，{zone}的判断是「{LEVEL_META[level]['label']}」。"
            f"{top['point_name']} 最新确认的累计位移为 {top['latest_value']} mm；{evidence_sentence}。"
            f"{len(points)} 个已确认测点中有 {len(zone_result['top_points'])} 个达到当前最高等级。"
        )
        if top.get("last_delta") is None:
            summary += " 该测点只有单次已确认读数，变化速度无法计算，请结合后续复核数据判断。"
        if issues:
            summary += " 读数检查还发现疑点：" + "；".join(i["message"] for i in issues)
        recommendations = [
            f"先核对 {top['point_id']} 的原始截图、确认读数、测点编号和测量时间是否正确。",
            f"请相关人员到{zone}对应的实际坡面巡查，重点看裂缝、渗水、台阶变形或设备状态。",
            "本系统仅根据你确认的截图读数给出教学辅助判断，不替代连续专业监测；请按实际预案决定是否加密观测或上报。",
            "补充同一测点后续时间点的截图读数并再次确认，复核趋势是否持续。",
        ]
    elif issues:
        status = "data_quality_review"
        issue = issues[0]
        summary = (
            f"截至 {when}，你确认的截图读数中暂时没有测点达到预警线，但 {issue['point_id']} 的读数变化存在疑点：{issue['message']}"
        )
        recommendations = [
            f"检查 {issue['point_id']} 的原始截图、确认数值、时间间隔和测点编号。",
            "补充下一时间点的截图并确认后再观察；如果异常持续，再按当前预警标准判断。",
            "保留原始截图与确认记录，作为复核依据。",
        ]
    else:
        summary = (
            f"截至 {when}，基于已人工确认的 {len(points)} 个测点截图读数，没有测点达到当前预警线。"
            "该结论只针对目前确认到的读数；若存在单次记录，尚不能据此判断变化趋势。建议继续补充同一测点不同时间的读数。"
        )
        recommendations = [
            "继续补充同一测点不同时间的截图读数并确认，形成可用于趋势判断的序列。",
            "如果后续读数累计升高到预警线，或变化速度持续加快，再按当前标准处理。",
        ]
        if level == "blue":
            status = "monitoring"
            summary = f"截至 {when}，基于你确认的截图读数，{zone}目前只有蓝色提醒，建议继续补充后续读数观察变化。"
    return summary, recommendations, status


def run_assessment(
    db: Database,
    as_of: str | None = None,
    zone: str | None = None,
    goal: str | None = None,
    source_kind: str | None = None,
) -> dict:
    """运行一次完整的风险研判 Agent：读取数据→趋势→比较→规则决策→解释。

    默认优先使用教学回放夹具（旧测试兼容）；空白项目中仅有人工确认识图读数时，
    自动改用 local_image_ocr 的累计位移读数。
    """
    active_rules = get_active_rule(db)
    version = active_rules.get("version", "?")
    if source_kind is None:
        has_sim = db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='simulated_replay'") > 0
        has_local = db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind=? AND metric='cumulative_displacement_mm'", (SOURCE_LOCAL,)) > 0
        source_kind = "simulated_replay" if has_sim else (SOURCE_LOCAL if has_local else "")
    if not source_kind:
        raise AgentError("当前还没有可用于风险研判的数据。请先在「看懂界面」上传截图并确认识别出的累计位移读数。")
    if source_kind == SOURCE_LOCAL:
        dates = get_local_dates(db)
        if not dates:
            raise AgentError("当前没有已确认的累计位移读数，无法运行风险研判。")
        if not as_of or as_of not in dates:
            as_of = dates[-1]
        snapshots = get_local_snapshots(db, active_rules, as_of)
        if not snapshots:
            raise AgentError("所选时刻之前没有已确认的累计位移读数。")
        zone = (zone or "").strip() or snapshots[0]["zone"]
        goal = goal or f"基于已确认识图读数，看看 {as_of} 的{zone}有没有风险"
    else:
        source_kind = "simulated_replay"
        as_of = as_of or FINAL_AS_OF
        zone = (zone or "东帮示范坡面").strip()
        goal = goal or f"看看 {as_of} 的{zone}有没有风险，并给出处理建议"
        snapshots = get_snapshots(db, as_of, active_rules)
    zone_snapshots = [s for s in snapshots if s.get("zone") == zone and s["n"] > 0]
    if not zone_snapshots:
        available = "、".join(dict.fromkeys(s["zone"] for s in snapshots))
        raise AgentError(f"所选范围“{zone}”在 {as_of} 没有可用读数。可选范围：{available or '无'}。")
    trace: list[dict] = []
    t0 = time.perf_counter()
    trace.append(
        _trace_step(
            1,
            "感知",
            "load_monitoring_context",
            "读取任务目标、生效规则与回放数据",
            {"goal": goal, "as_of": as_of, "zone": zone},
            {"rule_version": version, "series_count": len(snapshots), "zone_series_count": len(zone_snapshots)},
            t0,
        )
    )
    t1 = time.perf_counter()
    trace.append(
        _trace_step(
            2,
            "分析",
            "analyze_trend",
            "计算累计位移、日增量、近期回归斜率与质量标记",
            {"points": [s["point_id"] for s in snapshots]},
            {
                "features": [
                    {
                        "point_id": s["point_id"],
                        "latest_value_mm": s["latest_value"],
                        "last_delta_mm": s["last_delta"],
                        "last_rate_mm_per_day": s["last_rate"],
                        "regression_rate_recent": s["regression_rate_recent"],
                        "quality_status": s["quality_status"],
                    }
                    for s in snapshots
                ]
            },
            t1,
        )
    )
    t2 = time.perf_counter()
    comparison = analytics.build_comparison(snapshots, zone, "" if source_kind == SOURCE_LOCAL else CONTROL_ZONE)
    trace.append(
        _trace_step(
            3,
            "分析",
            "compare_multisource",
            "跨测点、跨传感器并对照稳定基准区",
            {"target_zone": zone, "control_zone": CONTROL_ZONE},
            {
                "target_mean_rate": comparison["target_mean_rate"],
                "control_mean_rate": comparison["control_mean_rate"],
                "rate_difference": comparison["rate_difference"],
                "interpretation": comparison["interpretation"],
            },
            t2,
        )
    )
    t3 = time.perf_counter()
    zone_result = rule_engine.assess_zone(snapshots, zone, active_rules)
    trace.append(
        _trace_step(
            4,
            "决策",
            "assess_risk_by_rules",
            "应用持续性与多源印证规则并确定区域等级",
            {"rule_version": version, "persistence": active_rules.get("persistence"), "corroboration_enabled": active_rules.get("corroboration", {}).get("enabled")},
            {
                "zone": zone,
                "level": zone_result["level"],
                "level_label": zone_result["level_label"],
                "points": [
                    {
                        "point_id": p["point_id"],
                        "raw_level": p["raw_level"],
                        "final_level": p["level"],
                        "triggers": p["triggers"],
                        "corroborated_by": p["corroborated_by"],
                        "downgraded_reasons": p["downgraded_reasons"],
                        "consecutive_counts": p["consecutive_counts"],
                    }
                    for p in zone_result["points"]
                ],
            },
            t3,
        )
    )
    if source_kind == SOURCE_LOCAL:
        summary, recommendations, status = _local_template_summary(zone_result, snapshots, active_rules)
    else:
        summary, recommendations, status = _template_summary(zone_result, comparison, snapshots)
    explanation_source = "确定性模板（离线回放）"
    ai_error = None
    if config.PROVIDER == "huawei_maas":
        t4 = time.perf_counter()
        context = {
            "as_of": as_of,
            "zone": zone,
            "rule_version": version,
            "risk_level": zone_result["level"],
            "risk_label": zone_result["level_label"],
            "points": zone_result["points"],
            "data_quality_issues": [i for s in zone_snapshots for i in s.get("quality_issues", [])],
            "deterministic_summary": summary,
            "recommendations": recommendations,
        }
        try:
            summary, model_name = llm.explain_with_huawei(context, summary)
            explanation_source = f"华为云模型解释：{model_name}"
            trace.append(
                _trace_step(
                    5,
                    "决策",
                    "huawei_maas_explain",
                    "由大模型把确定性结论解释为值班语言",
                    {"model": model_name, "rule_version": version},
                    {"explanation_source": explanation_source},
                    t4,
                )
            )
        except Exception as exc:
            ai_error = str(exc)[:240]
            explanation_source = "确定性模板（华为云解释失败后的回退）"
            trace.append(
                _trace_step(
                    5,
                    "决策",
                    "huawei_maas_explain",
                    "模型解释失败，保留确定性结论与模板说明",
                    {"model": config.HUAWEI_MAAS_MODEL},
                    {"error": ai_error},
                    t4,
                )
            )

    data_quality_issues = [
        {**issue, "zone": s["zone"], "point_name": s["point_name"]}
        for s in zone_snapshots
        for issue in s.get("quality_issues", [])
    ]
    result = {
        "source_kind": source_kind,
        "zone_result": zone_result,
        "comparison": comparison,
        "summary": summary,
        "recommendations": recommendations,
        "decision_status": status,
        "data_quality_issues": data_quality_issues,
        "explanation_source": explanation_source,
        "ai_error": ai_error,
        "snapshot_features": [
            {
                "point_id": s["point_id"],
                "latest_value": s["latest_value"],
                "last_delta": s["last_delta"],
                "last_rate": s["last_rate"],
                "regression_rate_recent": s["regression_rate_recent"],
                "quality_status": s["quality_status"],
            }
            for s in snapshots
        ],
        "rule_version": version,
        "as_of": max(s["end"] for s in zone_snapshots),
        "disclaimer": active_rules.get("disclaimer"),
    }
    now = now_iso()
    run_id = db.insert(
        "agent_runs",
        {
            "kind": "risk_assessment",
            "title": f"风险分析 · {zone}",
            "as_of": as_of,
            "zone": zone,
            "goal": goal,
            "provider": config.PROVIDER if config.PROVIDER == "huawei_maas" else "offline",
            "rule_version": version,
            "risk_level": zone_result["level"],
            "status": status,
            "result_json": dumps(result),
            "trace_json": dumps(trace),
            "created_at": now,
        },
    )
    return get_run(db, run_id)


def get_run(db: Database, run_id: int) -> dict:
    row = db.one("SELECT * FROM agent_runs WHERE id = ?", (run_id,))
    if not row:
        raise NotFound("Agent 运行记录不存在")
    out = dict(row)
    out["result"] = loads(out.pop("result_json", None), {})
    out["trace"] = loads(out.pop("trace_json", None), [])
    wo = db.one("SELECT * FROM work_orders WHERE run_id = ? ORDER BY id DESC LIMIT 1", (run_id,))
    out["work_order"] = get_work_order(db, wo["id"]) if wo else None
    return out


def list_runs(db: Database, kind: str | None = None, limit: int = 30) -> list[dict]:
    if kind:
        rows = db.query("SELECT * FROM agent_runs WHERE kind = ? ORDER BY id DESC LIMIT ?", (kind, limit))
    else:
        rows = db.query("SELECT * FROM agent_runs ORDER BY id DESC LIMIT ?", (limit,))
    output = []
    for row in rows:
        out = dict(row)
        result = loads(out.pop("result_json", None), {})
        trace = loads(out.pop("trace_json", None), [])
        out["result_summary"] = {
            "summary": result.get("summary"),
            "zone_result": result.get("zone_result"),
            "comparison": result.get("comparison"),
            "recommendations": result.get("recommendations"),
            "decision_status": result.get("decision_status"),
            "explanation_source": result.get("explanation_source"),
            "evidence_id": result.get("evidence_id"),
            "screen_type": result.get("screen_type"),
            "inserted": result.get("inserted"),
        }
        out["trace"] = trace
        wo = db.one("SELECT * FROM work_orders WHERE run_id = ? ORDER BY id DESC LIMIT 1", (out["id"],))
        out["work_order"] = _hydrate_work_order(wo) if wo else None
        output.append(out)
    return output


def _hydrate_work_order(row: dict | None) -> dict | None:
    if not row:
        return None
    out = dict(row)
    out["actions"] = loads(out.pop("actions_json", None), [])
    return out


def get_work_order(db: Database, work_order_id: int) -> dict:
    row = db.one("SELECT * FROM work_orders WHERE id = ?", (work_order_id,))
    if not row:
        raise NotFound("工单不存在")
    out = _hydrate_work_order(row)
    out["feedback"] = db.query("SELECT * FROM feedback WHERE work_order_id = ? ORDER BY id", (work_order_id,))
    return out


def approve_and_execute(db: Database, run_id: int, actor: str = "演示值班负责人") -> dict:
    """人工审批后执行：生成工单并模拟多渠道派单，等待处置反馈。"""
    run = get_run(db, run_id)
    if run["kind"] != "risk_assessment":
        raise Conflict("只有风险分析的结果才能生成处理工单")
    if run.get("work_order"):
        return get_work_order(db, run["work_order"]["id"])
    level = run.get("risk_level") or "none"
    if level not in ALERT_LEVELS:
        raise Conflict("未达到预警等级，不需要审批派单；可按建议进行日常监测或数据质量核查")
    now = now_iso()
    code = f"WO-{datetime.now().strftime('%Y%m%d')}-{run_id:03d}"
    zone = run["result"]["zone_result"]["zone"]
    title = f"{zone} · {LEVEL_META[level]['short']}预警处置"
    actions = [
        {"at": now, "channel": "系统告警", "target": "值班调度台", "content": f"【教学模拟】{title} 已批准发布，请立即查看判断依据。", "simulated": True},
        {"at": now, "channel": "模拟短信/邮件", "target": "地测科负责人", "content": f"【教学模拟】{title}，请组织原始数据复核与现场巡视。", "simulated": True},
        {"at": now, "channel": "处置工单", "target": "边坡巡查班组", "content": "请核查现场裂缝、渗水与设备状态，并回填处置结果。", "simulated": True},
    ]
    wo_id = db.insert(
        "work_orders",
        {
            "code": code,
            "run_id": run_id,
            "title": title,
            "risk_level": level,
            "status": "awaiting_feedback",
            "actions_json": dumps(actions),
            "created_by": actor,
            "created_at": now,
            "approved_at": now,
            "closed_at": None,
        },
    )
    trace = run["trace"]
    trace.append(
        {
            "seq": len(trace) + 1,
            "phase": "执行",
            "tool": "approve_and_dispatch",
            "title": "人工批准后生成工单并模拟多渠道派单",
            "input": {"run_id": run_id, "approved_by": actor, "risk_level": level},
            "output": {"work_order_code": code, "channels": [a["channel"] for a in actions], "simulated": True, "status": "awaiting_feedback"},
            "status": "done",
            "elapsed_ms": 0.1,
        }
    )
    db.execute("UPDATE agent_runs SET status=?, trace_json=? WHERE id=?", ("awaiting_feedback", dumps(trace), run_id))
    return get_work_order(db, wo_id)


def _next_candidate_version(db: Database) -> str:
    versions = [r["version"] for r in db.query("SELECT version FROM rule_versions")]
    versions += [r["candidate_version"] for r in db.query("SELECT candidate_version FROM rule_proposals")]
    numbers = []
    for v in versions:
        try:
            numbers.append(int(str(v).lstrip("vV")))
        except ValueError:
            continue
    return f"v{max(numbers, default=1) + 1}"


def _hydrate_proposal(db: Database, row: dict) -> dict:
    out = dict(row)
    out["rules"] = loads(out.pop("rules_json", None), {})
    out["metrics"] = loads(out.pop("metrics_json", None), {})
    base = db.one("SELECT rules_json FROM rule_versions WHERE version = ?", (out["base_version"],))
    if base:
        base_rules = loads(base["rules_json"], {})
        out["changes"] = rule_engine.rule_diff_summary(base_rules, out["rules"])
    else:
        out["changes"] = []
    return out


def get_proposal(db: Database, proposal_id: int) -> dict:
    row = db.one("SELECT * FROM rule_proposals WHERE id = ?", (proposal_id,))
    if not row:
        raise NotFound("规则优化提案不存在")
    return _hydrate_proposal(db, row)


def list_proposals(db: Database) -> list[dict]:
    return [_hydrate_proposal(db, r) for r in db.query("SELECT * FROM rule_proposals ORDER BY id DESC")]


def submit_feedback(
    db: Database,
    work_order_id: int,
    outcome: str,
    cause: str = "",
    comment: str = "",
    actor: str = "演示值班负责人",
) -> dict:
    """记录人工处置反馈；对负反馈自动触发规则优化提案与回放评测。"""
    if outcome not in FEEDBACK_OUTCOMES:
        raise AgentError("未知的反馈类型")
    wo = get_work_order(db, work_order_id)
    if wo["status"] != "awaiting_feedback":
        raise Conflict("该工单已反馈或不在待反馈状态")
    now = now_iso()
    fb_id = db.insert(
        "feedback",
        {
            "work_order_id": work_order_id,
            "outcome": outcome,
            "cause": cause.strip(),
            "comment": comment.strip(),
            "actor": actor,
            "created_at": now,
        },
    )
    db.execute("UPDATE work_orders SET status='closed', closed_at=? WHERE id=?", (now, work_order_id))
    run = get_run(db, wo["run_id"])
    trace = run["trace"]
    trace.append(
        {
            "seq": len(trace) + 1,
            "phase": "反馈",
            "tool": "record_human_feedback",
            "title": "记录现场复核与处置结果",
            "input": {"work_order_code": wo["code"], "actor": actor},
            "output": {"outcome": outcome, "outcome_label": FEEDBACK_OUTCOMES[outcome]["label"], "cause": cause, "comment": comment},
            "status": "done",
            "elapsed_ms": 0.1,
        }
    )
    db.execute("UPDATE agent_runs SET status=?, trace_json=? WHERE id=?", ("feedback_recorded", dumps(trace), wo["run_id"]))

    proposal = None
    proposal_message = ""
    active = get_active_rule(db)
    already_enabled = active.get("persistence", {}).get("enabled") and active.get("corroboration", {}).get("enabled")
    if outcome in ("false_positive", "sensor_fault") and not already_enabled:
        has_sim = db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='simulated_replay'") > 0
        if not has_sim:
            feedback_row = db.one("SELECT * FROM feedback WHERE id = ?", (fb_id,))
            return {
                "feedback": feedback_row,
                "work_order": get_work_order(db, work_order_id),
                "proposal": None,
                "proposal_message": "已记录你的反馈。当前项目没有固定回放评测集，本版本不会自动生成规则改进提案，以免用不充分的样本给出虚假的提升结论；反馈已保留，后续可结合更多已确认的连续读数人工评估规则。",
            }
        next_version = _next_candidate_version(db)
        candidate = optimizer.build_candidate(active, next_version)
        comparison = optimizer.compare_backtests(db, active, candidate)
        rationale = (
            f"工单 {wo['code']} 的人工反馈为“{FEEDBACK_OUTCOMES[outcome]['label']}”，原因：{cause or '未填写'}。"
            f"当前 {active.get('version')} 规则对单次越限立即报警，缺少持续性或多源印证门槛。"
            "候选规则只调整持续性条件与多源印证条件，不修改累计位移/速率的数值阈值。"
            "该提案必须经人工审批后方可生效。"
        )
        count = len(db.query("SELECT id FROM rule_proposals"))
        proposal_code = f"RP-{next_version}-{count + 1:03d}"
        pid = db.insert(
            "rule_proposals",
            {
                "proposal_code": proposal_code,
                "base_version": active.get("version", "v1"),
                "candidate_version": next_version,
                "rules_json": dumps(candidate),
                "rationale": rationale,
                "trigger_feedback_id": fb_id,
                "metrics_json": dumps(comparison),
                "status": "proposed",
                "created_at": now_iso(),
                "decided_at": None,
                "decided_by": None,
            },
        )
        proposal = get_proposal(db, pid)
        proposal_message = "已根据负反馈生成候选规则并完成历史回放对照，等待人工审批。"
    elif outcome not in ("false_positive", "sensor_fault"):
        proposal_message = "反馈为有效或无需规则调整，未生成优化提案。"
    else:
        proposal_message = "当前生效规则已包含持续性与多源印证门槛，本反馈不自动生成新提案；可在后续积累样本后再评估。"
    feedback_row = db.one("SELECT * FROM feedback WHERE id = ?", (fb_id,))
    return {"feedback": feedback_row, "work_order": get_work_order(db, work_order_id), "proposal": proposal, "proposal_message": proposal_message}


def approve_proposal(db: Database, proposal_id: int, actor: str = "演示指导教师") -> dict:
    prop = get_proposal(db, proposal_id)
    if prop["status"] != "proposed":
        raise Conflict("该提案已处理，不能重复审批")
    now = now_iso()
    candidate = prop["rules"]
    db.execute("UPDATE rule_versions SET status='archived' WHERE status='active'")
    db.insert(
        "rule_versions",
        {
            "version": prop["candidate_version"],
            "status": "active",
            "rules_json": dumps(candidate),
            "note": f"由规则提案 {prop['proposal_code']} 批准启用；{candidate.get('change_note', '')}",
            "created_at": now,
            "activated_at": now,
        },
    )
    db.execute(
        "UPDATE rule_proposals SET status='approved', decided_at=?, decided_by=? WHERE id=?",
        (now, actor, proposal_id),
    )
    # 将审批动作追加到触发它的那次 Agent 运行轨迹。
    if prop.get("trigger_feedback_id"):
        fb = db.one("SELECT * FROM feedback WHERE id=?", (prop["trigger_feedback_id"],))
        if fb:
            wo = db.one("SELECT * FROM work_orders WHERE id=?", (fb["work_order_id"],))
            if wo:
                run = get_run(db, wo["run_id"])
                trace = run["trace"]
                trace.append(
                    {
                        "seq": len(trace) + 1,
                        "phase": "优化",
                        "tool": "approve_and_activate_rule",
                        "title": "人工审批候选规则并切换生效版本",
                        "input": {"proposal_code": prop["proposal_code"], "approved_by": actor},
                        "output": {
                            "old_version": prop["base_version"],
                            "new_version": prop["candidate_version"],
                            "backtest_before": {k: prop["metrics"]["baseline"][k] for k in ("fp", "f1", "accuracy")},
                            "backtest_after": {k: prop["metrics"]["candidate"][k] for k in ("fp", "f1", "accuracy")},
                        },
                        "status": "done",
                        "elapsed_ms": 0.1,
                    }
                )
                db.execute("UPDATE agent_runs SET trace_json=? WHERE id=?", (dumps(trace), run["id"]))
    return {"proposal": get_proposal(db, proposal_id), "active_rule": get_active_rule(db)}


def reject_proposal(db: Database, proposal_id: int, actor: str = "演示指导教师") -> dict:
    prop = get_proposal(db, proposal_id)
    if prop["status"] != "proposed":
        raise Conflict("该提案已处理")
    now = now_iso()
    db.execute(
        "UPDATE rule_proposals SET status='rejected', decided_at=?, decided_by=? WHERE id=?",
        (now, actor, proposal_id),
    )
    return {"proposal": get_proposal(db, proposal_id)}


def list_rule_versions(db: Database) -> list[dict]:
    rows = db.query("SELECT * FROM rule_versions ORDER BY id DESC")
    out = []
    for row in rows:
        item = dict(row)
        item["rules"] = loads(item.pop("rules_json"), {})
        out.append(item)
    return out
