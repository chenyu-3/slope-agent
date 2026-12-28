from __future__ import annotations

import base64
import io
import math
import re
import time
from datetime import datetime

from PIL import Image

from . import llm
from .db import TZ
from .local_vision import prepare_image


PAGE_TYPE_LABELS = {
    "monitoring_table": "监测数据 / 读数页面",
    "trend_or_curve": "趋势 / 曲线展示页面",
    "dashboard": "综合监测大屏",
    "alert_management": "预警 / 报警与处置页面",
    "device_management": "设备状态 / 设备管理页面",
    "threshold_config": "阈值 / 预警规则设置页面",
    "other": "其他监测界面",
    "unknown": "暂未确定页面类型",
}

METRIC_INFO = {
    "cumulative_displacement_mm": {"label": "累计位移", "unit": "mm", "kind": "length"},
    "displacement_rate_mm_per_day": {"label": "变化速度", "unit": "mm/d", "kind": "rate"},
    "crack_width_mm": {"label": "裂缝宽度", "unit": "mm", "kind": "length"},
    "rainfall_mm": {"label": "降雨量", "unit": "mm", "kind": "length"},
}

VISION_SYSTEM_PROMPT = """你是高精度的工业监测软件截图 OCR 与字段抽取引擎。用户会给你一张截图。请仔细读取图片中所有清晰可见的文字，并抽取其中可以确认的监测读数。

只返回一个合法 JSON 对象，不要 Markdown 代码围栏，不要额外解释。JSON 结构必须为：
{
  "page_type": "monitoring_table | dashboard | trend_or_curve | alert_management | device_management | threshold_config | other | unknown",
  "title": "页面标题，最多100字，没有就空字符串",
  "summary": "1-2句中文，说明这张图是什么页面、有什么主要信息",
  "capabilities": ["画面中能确定的功能线索，例如 监测数据查看、趋势曲线、预警提示，最多6项"],
  "lines": [{"text": "按从上到下、从左到右转录的一行文字", "confidence": 0.0到1.0}],
  "readings": [{
    "metric": "cumulative_displacement_mm | displacement_rate_mm_per_day | crack_width_mm | rainfall_mm",
    "point_id": "测点或设备编号，例如 GNSS-07；没有就留空",
    "point_name": "测点名称，例如 东帮 GNSS-07；没有就留空",
    "value": 36.8,
    "unit": "mm 或 mm/d",
    "raw_value": "截图上原样显示的数值字符串，例如 +5.2 或 1.2",
    "raw_unit": "截图上原样显示的单位，例如 mm、cm、mm/天；没有写单位就留空",
    "observed_at": "与这些读数对应的测量时间，ISO 格式如 2026-12-24T10:30:00+08:00；图上没有就 null",
    "confidence": 0.0到1.0,
    "evidence": "支持这个读数的截图原文片段"
  }],
  "other_readings": [{
    "metric_label": "其他明确可见的监测指标名称，例如 渗压、温度、水位高程、锚索力、振动速度",
    "point_id": "测点/设备/编号；没有就留空",
    "point_name": "测点或监测对象名称；没有就留空",
    "value": 69.48,
    "unit": "截图上的单位，例如 kPa、℃、m、kN、mm/s",
    "observed_at": "对应采集时间 ISO 格式；无法确认填 null",
    "confidence": 0.0到1.0,
    "evidence": "截图原文片段"
  }],
  "limitations": ["看不清、不确定或可能错的内容，最多4条"]
}

抽取规则：
1. lines 要尽可能完整：表格单元格、卡片标题、读数、单位、测点编号、时间以及醒目的按钮/提示文字都应转录。保持行序，不要把两个独立行的文字捏造成一句。
2. 只转录你确实看见的文字；模糊或不确定的字可以用 [?] 标记，不要凭常识补全。数值、正负号、小数点和单位必须仔细区分。
3. readings 只抽取四类边坡指标：累计位移(cumulative_displacement_mm)、变化速度/速率(displacement_rate_mm_per_day)、裂缝宽度(crack_width_mm)、降雨量(rainfall_mm)。不要把日期、坐标、编号、图表刻度、阈值设置里的数字当成监测读数。
4. value 必须是换算后的数字，unit 必须是对应的标准单位 mm 或 mm/d。例如原始值 3.6 cm 要写 value=36, unit="mm", raw_value="3.6", raw_unit="cm"；速率 1.2 cm/天 要写 value=12, unit="mm/d", raw_value="1.2", raw_unit="cm/天"。千万不要同时写换算后的 value 和未换算的 cm 单位。
5. 如果截图有数值但没有写单位，value 保持原数字、unit 使用该指标的标准单位，并在 limitations 里说明单位是缺失/不确定的。
6. 如果同一条读数有多个测点，每个测点/每个指标分别输出一条 reading。没有足够明确的读数时 readings 返回空数组，不要为了凑数而编造。
7. observed_at 只在截图有相应时间时填写；如果只有日期没有时间也可以填当天 00:00:00+08:00；无法确认时填 null，不要用当前时间猜测。
8. confidence 表示你对该条目准确的把握程度。看不清应该降低 confidence 并在 limitations 说明。
9. **other_readings 用于其他监测项**：截图中明确表格行/卡片里的其他传感器读数（如渗压、温度、水位高程、锚索力、振动速度、倾角等）不要丢弃，也不要硬塞进 readings，而是按界面实际的指标名称、数值、单位、测点、时间逐条放进 other_readings。这是本轮识图的重要输出，能抽多少真实可见的就抽多少，表格通常每行/每个指标一条。不要把菜单数量、图表轴刻度、阈值设置数字放进去；看不清就不放。
10. 只输出 JSON，不要输出思考过程；确认 JSON 完整闭合。"""

VISION_USER_PROMPT = "请逐行转录这张截图的全部可见文字，按规则抽取四类边坡监测读数和所有其他可见监测项，只返回指定结构的完整 JSON。"


def _clamp_confidence(value, default=None):
    if isinstance(value, bool) or value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    if number > 1.0 and number <= 100.0:
        number /= 100.0
    return round(max(0.0, min(1.0, number)), 4)


def _text(value, limit: int = 500) -> str:
    if value is None:
        return ""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value)).strip()[:limit]


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        cleaned = str(value).strip().replace(",", "").replace("，", "")
        match = re.search(r"[+-]?\d+(?:\.\d+)?", cleaned)
        if not match:
            return None
        number = float(match.group(0))
    if not math.isfinite(number) or abs(number) > 1_000_000:
        return None
    return number


def _time(value, uploaded_at: str) -> tuple[str, bool]:
    raw = str(value or "").strip()
    if not raw or raw.lower() in {"null", "none", "unknown", "无", "未知"}:
        return uploaded_at, False
    candidate = raw.replace("年", "-").replace("月", "-").replace("日", " ").replace("时", ":").replace("分", ":").replace("秒", "").strip()
    candidate = re.sub(r"\s+", " ", candidate)
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        # 容忍“2026-12-24 10:30”这类无秒格式
        try:
            dt = datetime.strptime(candidate[:19], "%Y-%m-%d %H:%M:%S" if len(candidate) >= 19 else "%Y-%m-%d %H:%M")
        except ValueError:
            return uploaded_at, False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    else:
        dt = dt.astimezone(TZ)
    return dt.isoformat(timespec="seconds"), True


def _convert_read_unit(metric: str, value: float, raw_unit: str, reported_unit: str) -> tuple[float, bool]:
    """把模型明确标为 cm/m 的原始读数换算到 mm / mm/天；返回值和是否缺失单位。"""
    info = METRIC_INFO[metric]
    unit = (reported_unit or raw_unit or "").strip().lower().replace("／", "/").replace("·", "/").replace(" ", "")
    canonical = info["unit"]
    if not unit:
        return value, True
    if re.fullmatch(r"mm|毫米", unit):
        if info["kind"] == "rate":
            return value, True  # 速率只有 mm 没有写“每天”，仍提醒人工核对
        return value, False
    if unit in {"mm/d", "mm/天", "mm/日", "mm·d", "mm.d"}:
        return value, False
    if "cm" in unit or "厘米" in unit:
        if "m" in unit and "cm" not in unit and "厘米" not in unit:
            return value * 1000.0, False
        return value * 10.0, False
    if info["kind"] == "length" and (unit == "m" or "米" in unit):
        # 避免把 mm / cm 中的 m 当成米
        if "mm" not in unit and "cm" not in unit and "毫米" not in unit and "厘米" not in unit:
            return value * 1000.0, False
    # 模型返回了标准单位写法但单位换算说明不标准：保留 value，只按标准单位处理
    if unit == canonical.lower() or unit in {"mm/天", "mm/d"}:
        return value, False
    return value, True


def normalize_vision_payload(
    payload: dict,
    settings: dict,
    elapsed_ms: float,
    original_size: tuple[int, int],
    prepared_size: tuple[int, int],
    uploaded_at: str,
    provider_label: str = "",
    local_endpoint: bool = False,
) -> dict:
    """把大模型返回的 JSON 规范成与本地 OCR 相同的 analysis 结构，并做严格校验。"""
    if not isinstance(payload, dict):
        raise llm.ModelError("大模型没有返回 JSON 对象。")
    raw_lines = payload.get("lines")
    lines: list[dict] = []
    if isinstance(raw_lines, str):
        raw_lines = [{"text": line, "confidence": None} for line in raw_lines.splitlines() if line.strip()]
    if isinstance(raw_lines, list):
        for item in raw_lines[:600]:
            if isinstance(item, dict):
                text = _text(item.get("text"), 600)
                conf = _clamp_confidence(item.get("confidence"))
            elif isinstance(item, str):
                text, conf = _text(item, 600), None
            else:
                continue
            if text:
                lines.append({"text": text, "confidence": conf})
    raw_other = payload.get("other_readings")
    if not isinstance(raw_other, list):
        raw_other = payload.get("extra_readings") if isinstance(payload.get("extra_readings"), list) else []
    other_readings: list[dict] = []
    other_seen: set[tuple] = set()

    def add_other(item: dict, fallback_label: str = "") -> None:
        if not isinstance(item, dict) or len(other_readings) >= 80:
            return
        label = _text(item.get("metric_label") or item.get("label") or fallback_label, 60)
        value = _number(item.get("value"))
        if not label or value is None:
            return
        unit = _text(item.get("unit") or item.get("raw_unit"), 30)
        point_id = _text(item.get("point_id") or item.get("point"), 60)
        point_name = _text(item.get("point_name"), 100)
        observed_at, from_image = _time(item.get("observed_at"), uploaded_at)
        evidence = _text(item.get("evidence") or item.get("raw_text"), 300)
        conf = _clamp_confidence(item.get("confidence"))
        key = (label, round(value, 6), unit, point_id or point_name, observed_at if from_image else "")
        if key in other_seen:
            return
        other_seen.add(key)
        other_readings.append(
            {
                "metric_label": label,
                "point_id": point_id,
                "point_name": point_name,
                "value": round(value, 4),
                "unit": unit or "未标注",
                "observed_at": observed_at,
                "time_from_image": from_image,
                "confidence": conf,
                "raw_text": evidence,
            }
        )

    for item in raw_other[:120]:
        add_other(item)
    raw_readings = payload.get("readings")
    if not isinstance(raw_readings, list):
        raw_readings = payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
    if not raw_readings:
        # 容忍有些模型把 rows 或 values 用作读数数组
        for alt in ("rows", "values"):
            if isinstance(payload.get(alt), list):
                raw_readings = payload[alt]
                break
    candidates: list[dict] = []
    seen: set[tuple] = set()
    for item in raw_readings[:80]:
        if not isinstance(item, dict):
            continue
        metric = str(item.get("metric") or "").strip()
        if metric not in METRIC_INFO:
            # 有些模型会把其他监测项也填进 readings；保留为额外读数，不能静默丢掉全部成果。
            add_other(item, _text(item.get("metric_label"), 60))
            continue
        info = METRIC_INFO[metric]
        value = _number(item.get("value"))
        if value is None:
            continue
        raw_value = _text(item.get("raw_value"), 80) or (str(item.get("value")) if item.get("value") is not None else "")
        raw_unit = _text(item.get("raw_unit"), 40)
        reported_unit = _text(item.get("unit"), 40)
        value, missing_unit = _convert_read_unit(metric, value, raw_unit, reported_unit)
        value = round(value, 4)
        if abs(value) > 1_000_000:
            continue
        point_id = _text(item.get("point_id") or item.get("point"), 40) or "IMG-P1"
        point_name = _text(item.get("point_name"), 80) or ("新截图测点" if point_id.startswith("IMG-P") else point_id)
        observed_at, from_image = _time(item.get("observed_at"), uploaded_at)
        confidence = _clamp_confidence(item.get("confidence"))
        assumed = bool(item.get("unit_assumed")) or missing_unit
        evidence = _text(item.get("evidence") or item.get("raw_text"), 500)
        key = (metric, value, point_id, observed_at)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(
            {
                "metric": metric,
                "metric_label": info["label"],
                "value": value,
                "unit": info["unit"],
                "raw_value": raw_value,
                "raw_unit": raw_unit,
                "point_id": point_id,
                "point_name": point_name,
                "observed_at": observed_at,
                "time_from_image": from_image,
                "confidence": confidence,
                "raw_text": evidence,
                "unit_assumed": assumed,
                "needs_review": True,
            }
        )
    if not lines and not candidates and not other_readings:
        raise llm.ModelError("大模型没有返回可用的识别文字或读数。")
    overall = _clamp_confidence(payload.get("average_confidence") or payload.get("avg_confidence"))
    cand_conf = [c["confidence"] for c in candidates if c["confidence"] is not None]
    line_confs = [l["confidence"] for l in lines if l["confidence"] is not None]
    avg_conf = round(sum(line_confs) / len(line_confs), 4) if line_confs else (overall or (round(sum(cand_conf) / len(cand_conf), 4) if cand_conf else None))
    line_fallback_conf = overall if overall is not None else (round(sum(line_confs) / len(line_confs), 4) if line_confs else 0.5)
    # 对模型没有给把握度的读数不要借用其他条目的高置信度；统一按偏保守的 0.5 显示（有整体置信度才用整体值）。
    candidate_fallback_conf = overall if overall is not None else 0.5
    for line in lines:
        if line["confidence"] is None:
            line["confidence"] = line_fallback_conf
    for idx, cand in enumerate(candidates, 1):
        cand["temp_id"] = f"r{idx}"
        if cand["confidence"] is None:
            cand["confidence"] = candidate_fallback_conf
    for other in other_readings:
        if other["confidence"] is None:
            other["confidence"] = overall if overall is not None else 0.5
    page_type = str(payload.get("page_type") or "unknown").strip()
    category_label = PAGE_TYPE_LABELS.get(page_type)
    if not category_label:
        # 模型有时直接回中文字段：保留中文标签但归为 unknown，稍后由摘要显示
        supplied_label = _text(payload.get("page_type_label") or page_type, 60)
        category_label = supplied_label if supplied_label in PAGE_TYPE_LABELS.values() else "暂未确定页面类型"
        page_type = "unknown"
    title = _text(payload.get("title"), 120) or (lines[0]["text"] if lines else "")
    raw_caps = payload.get("capabilities")
    capabilities = [_text(c, 40) for c in raw_caps[:8] if _text(c, 40)] if isinstance(raw_caps, list) else []
    model_summary = _text(payload.get("summary"), 500)
    summary = f"大模型视觉识别判断这张图是「{category_label}」，共转录 {len(lines)} 行文字，找到 {len(candidates)} 条读数草稿。"
    if model_summary:
        summary += f"模型的理解：{model_summary}"
    if candidates:
        labels = "、".join(dict.fromkeys(c["metric_label"] for c in candidates))
        summary += f" 读数包括：{labels}。草稿仍需人工核对后才会入库。"
    elif other_readings:
        labels = "、".join(dict.fromkeys(o["metric_label"] for o in other_readings))
        summary += f" 没有四类边坡指标的标准化草稿，但另外识别到 {len(other_readings)} 条其他监测项：{labels}。它们会展示在下方供查看，当前不会自动进入可保存草稿。"
    else:
        summary += " 没有找到足够明确的四类指标读数；你仍可以查看全部转录文字，必要时手动补录。"
    raw_limits = payload.get("limitations")
    extra_limits = [_text(x, 240) for x in raw_limits[:6] if _text(x, 240)] if isinstance(raw_limits, list) else []
    limitations = [
        "本次文字和读数是接入的大模型通过视觉识别得到的，不是本机 RapidOCR 的结果。模型可能看错、漏读或补全不存在的内容，请务必对照原图并人工修改后再保存。",
        "自动抽取只是草稿，必须人工确认才会写入观测数据库。",
    ]
    if extra_limits:
        limitations.extend("模型自述的不确定之处：" + x for x in extra_limits)
    model = str(settings.get("model") or "").strip()
    provider_label = provider_label or "OpenAI 兼容大模型"
    engine = f"{provider_label} · {model} · 大模型视觉识别"
    tokens = [{"i": idx, "text": line["text"], "score": line["confidence"]} for idx, line in enumerate(lines)]
    return {
        "engine": engine,
        "engine_short": "大模型视觉",
        "recognition_mode": "llm_vision",
        "requested_engine": "llm_vision",
        "privacy": "local_model" if local_endpoint else "sent_to_model",
        "model": model,
        "provider_label": provider_label,
        "original_size": list(original_size),
        "processed_size": list(prepared_size),
        "ocr_ms": round(elapsed_ms, 1),
        "token_count": len(lines),
        "line_count": len(lines),
        "avg_confidence": avg_conf,
        "category": page_type,
        "category_label": category_label,
        "capabilities": capabilities,
        "title_guess": title,
        "summary": summary,
        "limitations": limitations,
        "lines": lines,
        "tokens": tokens,
        "candidates": candidates,
        "other_readings": other_readings,
    }


def analyze_image_with_llm(
    image: Image.Image,
    settings: dict,
    uploaded_at: str,
    provider_label: str = "",
    local_endpoint: bool = False,
) -> tuple[dict, Image.Image]:
    """把规范后的截图以 data URL 交给已配置的 OpenAI 兼容视觉模型，返回与本地 OCR 相同的 analysis。"""
    prepared, original_size, prepared_size = prepare_image(image)
    buffer = io.BytesIO()
    prepared.save(buffer, "PNG", optimize=True)
    mime = "image/png"
    data_url = f"data:{mime};base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    model = str(settings.get("model") or "").strip()
    base_url = str(settings.get("base_url") or "").strip()
    if not (base_url and model):
        raise llm.ModelError("大模型配置不完整，无法进行视觉识别。")
    client = llm.OpenAICompatibleClient(base_url, str(settings.get("api_key") or ""), model, int(settings.get("timeout") or 75))
    messages = [
        {"role": "system", "content": VISION_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": VISION_USER_PROMPT},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        },
    ]
    started = time.perf_counter()
    content = client.chat(messages, max_tokens=8192, temperature=0.0, response_format={"type": "json_object"})
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    try:
        payload = llm._extract_json(content)
    except llm.ModelError as exc:
        raise llm.ModelError("大模型没有返回可解析的识图 JSON，可能该模型不严格支持视觉结构化输出。") from exc
    result = normalize_vision_payload(payload, settings, elapsed_ms, original_size, prepared_size, uploaded_at, provider_label, local_endpoint)
    return result, prepared
