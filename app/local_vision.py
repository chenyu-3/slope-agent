from __future__ import annotations

import math
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from . import config
from .db import TZ


class LocalVisionError(RuntimeError):
    pass


_ENGINE = None
_ENGINE_LOCK = threading.Lock()


def _load_engine():
    """只在第一次识图时加载本地 RapidOCR/ONNX 模型，整个过程不访问网络。"""
    global _ENGINE
    if _ENGINE is not None:
        return _ENGINE
    vendor = config.ROOT_DIR / "local_packages"
    if not vendor.is_dir():
        raise LocalVisionError("本地识别组件尚未安装（缺少 local_packages 目录）。")
    if str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:  # pragma: no cover - depends on local installation
        raise LocalVisionError(f"本地 OCR 组件加载失败：{exc}") from exc
    with _ENGINE_LOCK:
        if _ENGINE is None:
            try:
                _ENGINE = RapidOCR()
            except Exception as exc:  # pragma: no cover
                raise LocalVisionError(f"本地 OCR 模型初始化失败：{exc}") from exc
    return _ENGINE


def prepare_image(image: Image.Image, max_side: int = 2000) -> tuple[Image.Image, tuple[int, int], tuple[int, int]]:
    """修正拍照方向、转 RGB、限制边长；返回用于识别的图和原尺寸/识别尺寸。"""
    original_size = image.size
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, "white")
        background.paste(image.convert("RGBA"), mask=image.convert("RGBA").split()[-1])
        image = background
    else:
        image = image.convert("RGB")
    w, h = image.size
    if max(w, h) > max_side:
        scale = max_side / max(w, h)
        image = image.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)
    return image, original_size, image.size


def _clean_text(value: str) -> str:
    value = str(value or "").replace("\u3000", " ").strip()
    value = re.sub(r"[ \t]+", " ", value)
    return value


def _bbox_from_points(box: Any) -> tuple[float, float, float, float]:
    pts = [(float(p[0]), float(p[1])) for p in box]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def run_ocr(image: Image.Image) -> tuple[list[dict], float]:
    """返回归一化的文字块和耗时；每个文字块包含文字、置信度、坐标。"""
    engine = _load_engine()
    import numpy as np

    rgb = image.convert("RGB")
    arr = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])
    started = time.perf_counter()
    result, _ = engine(arr)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    tokens: list[dict] = []
    for idx, item in enumerate(result or []):
        try:
            box, text, score = item
        except Exception:
            continue
        text = _clean_text(text)
        if not text:
            continue
        x0, y0, x1, y1 = _bbox_from_points(box)
        tokens.append(
            {
                "i": idx,
                "text": text,
                "score": round(float(score), 4),
                "box": [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in box],
                "x0": round(x0, 1),
                "y0": round(y0, 1),
                "x1": round(x1, 1),
                "y1": round(y1, 1),
                "cx": round((x0 + x1) / 2, 1),
                "cy": round((y0 + y1) / 2, 1),
                "w": round(x1 - x0, 1),
                "h": round(y1 - y0, 1),
            }
        )
    return tokens, elapsed_ms


def group_lines(tokens: list[dict]) -> list[dict]:
    """按纵向重叠把文字块聚成行，方便阅读和表格理解。"""
    if not tokens:
        return []
    ordered = sorted(tokens, key=lambda t: (t["cy"], t["x0"]))
    lines: list[dict] = []
    for tok in ordered:
        best = None
        best_overlap = 0.0
        for line in lines:
            overlap = min(line["y1"], tok["y1"]) - max(line["y0"], tok["y0"])
            if overlap > 0.42 * min(line["h"], tok["h"]) and overlap > best_overlap:
                best, best_overlap = line, overlap
        if best is None:
            lines.append({"y0": tok["y0"], "y1": tok["y1"], "h": tok["h"], "tokens": [tok]})
        else:
            best["tokens"].append(tok)
            best["y0"] = min(best["y0"], tok["y0"])
            best["y1"] = max(best["y1"], tok["y1"])
            best["h"] = max(best["h"], tok["h"])
    out = []
    for line in sorted(lines, key=lambda x: (x["y0"], x["tokens"][0]["x0"])):
        toks = sorted(line["tokens"], key=lambda t: t["x0"])
        text = " ".join(t["text"] for t in toks)
        text = re.sub(r"\s+([,.;:!?，。；：！？])", r"\1", text)
        out.append(
            {
                "text": text,
                "y0": round(line["y0"], 1),
                "y1": round(line["y1"], 1),
                "cy": round(sum(t["cy"] for t in toks) / len(toks), 1),
                "confidence": round(sum(t["score"] for t in toks) / len(toks), 4),
                "tokens": [t["i"] for t in toks],
            }
        )
    return out


_METRIC_SPECS = [
    {
        "key": "cumulative_displacement_mm",
        "label": "累计位移",
        "aliases": ["累计位移", "累计变形", "累计沉降", "总位移", "位移量", "累计变化量", "水平位移", "竖向位移", "表面位移", "深部位移"],
        "canonical_unit": "mm",
        "unit_kind": "length",
    },
    {
        "key": "displacement_rate_mm_per_day",
        "label": "变化速度",
        "aliases": ["位移速率", "变形速率", "变化速率", "位移速度", "变形速度", "日增量", "变化速度", "速率"],
        "canonical_unit": "mm/d",
        "unit_kind": "rate",
    },
    {
        "key": "crack_width_mm",
        "label": "裂缝宽度",
        "aliases": ["裂缝宽度", "裂缝计", "裂缝值", "裂缝变化", "裂缝开度"],
        "canonical_unit": "mm",
        "unit_kind": "length",
    },
    {
        "key": "rainfall_mm",
        "label": "降雨量",
        "aliases": ["降雨量", "雨量", "降水量", "累计雨量"],
        "canonical_unit": "mm",
        "unit_kind": "length",
    },
]


def _find_metric(text: str) -> tuple[dict | None, str | None]:
    normalized = text.replace(" ", "")
    for spec in _METRIC_SPECS:
        for alias in spec["aliases"]:
            if alias in normalized:
                return spec, alias
    return None, None


def classify_screen(tokens: list[dict], lines: list[dict]) -> tuple[str, str, list[str]]:
    text = " ".join(t["text"] for t in tokens)
    low = text.lower()
    caps: list[str] = []
    groups = [
        ("监测数据 / 读数", ["测点", "监测值", "累计位移", "监测数据", "测量时间", "测量值", "读数", "gnss", "测斜"]),
        ("趋势 / 曲线", ["趋势", "曲线", "变化", "位移速率", "变化速率", "沉降"]),
        ("预警 / 报警", ["预警", "报警", "告警", "预警等级", "预警信息", "报警记录", "处置"]),
        ("设备状态", ["设备管理", "设备名称", "设备类型", "设备状态", "在线", "离线", "传感器"]),
        ("阈值 / 规则设置", ["阈值", "预警规则", "预警阈值", "风险阈值"]),
        ("地图 / 三维场景", ["gis", "三维", "地图", "点位", "矿区"]),
        ("视频监控", ["视频", "监控", "摄像头"]),
        ("巡检 / 应急", ["巡检", "应急", "核实", "处置", "巡视"]),
    ]
    for label, keys in groups:
        hits = sum(1 for k in keys if k in low)
        if hits:
            caps.append(label)
    scores = {
        "alert": sum(low.count(k) for k in ["预警", "报警", "告警", "预警等级", "预警信息", "报警记录", "处置"]),
        "device": sum(low.count(k) for k in ["设备管理", "设备名称", "设备类型", "设备状态", "在线", "离线"]),
        "threshold": sum(low.count(k) for k in ["阈值", "预警规则", "预警阈值", "风险阈值"]),
        "trend": sum(low.count(k) for k in ["趋势", "曲线", "速率", "累计位移", "位移速率", "变化速率"]),
        "table": sum(low.count(k) for k in ["测点编号", "测点名称", "测量时间", "监测值", "读数", "累计位移", "测点", "监测数据"]),
        "dashboard": sum(low.count(k) for k in ["大屏", "综合态势", "实时监测", "监测预警", "驾驶舱"]),
    }
    if scores["threshold"] >= 2 and scores["threshold"] >= scores["alert"]:
        return "threshold_config", "阈值 / 预警规则设置页面", caps
    if scores["alert"] >= 2 and scores["alert"] >= scores["table"]:
        return "alert_management", "预警 / 报警与处置页面", caps
    if scores["device"] >= 2:
        return "device_management", "设备状态 / 设备管理页面", caps
    if scores["trend"] >= 2 and scores["trend"] >= scores["table"]:
        return "trend_or_curve", "趋势 / 曲线展示页面", caps
    if scores["dashboard"] >= 2 and scores["table"] <= scores["dashboard"]:
        return "dashboard", "综合监测大屏", caps
    if scores["table"] >= 2:
        return "monitoring_table", "监测数据 / 读数页面", caps
    return "unknown", "暂未确定页面类型", caps


_DATE_PATTERNS = [
    re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?[ T]*(\d{1,2})[:：时](\d{2})(?:[:：分](\d{2}))?"),
    re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?"),
]


def extract_datetime(text: str) -> str | None:
    m = _DATE_PATTERNS[0].search(text)
    if m:
        y, mo, d, hh, mm, ss = m.groups()
        try:
            return datetime(int(y), int(mo), int(d), int(hh), int(mm), int(ss or 0), tzinfo=TZ).isoformat(timespec="seconds")
        except ValueError:
            return None
    m = _DATE_PATTERNS[1].search(text)
    if m:
        y, mo, d = m.groups()
        try:
            return datetime(int(y), int(mo), int(d), 0, 0, 0, tzinfo=TZ).isoformat(timespec="seconds")
        except ValueError:
            return None
    return None


_UNIT_RE = r"(?:mm\s*/\s*(?:d|天|日)|mm\s*[·/]\s*d|mm|cm|m|毫米\s*/\s*(?:天|日|d)|毫米|厘米|米)"
_NUM_UNIT_RE = re.compile(r"([+-]?\d+(?:[.,]\d+)?)\s*(" + _UNIT_RE + r")?", re.I)
_POINT_RE = re.compile(
    r"(?:GNSS|INC|NPS|WPE|WPW|NPE|WPS|ZDH|SJJ|CJ)[-_]?[A-Za-z0-9]{1,12}|(?:测点|监测点|点号|点位)[:：\-_ ]?[A-Za-z0-9\u4e00-\u9fff-]{1,16}",
    re.I,
)


def _clean_number(text: str) -> float:
    return float(text.replace(",", ""))


def _convert_unit(spec: dict, value: float, unit_raw: str | None) -> tuple[float, str, bool]:
    """按指标把常见单位统一到 mm 或 mm/天；返回 (值, 单位, 是否假设单位)。"""
    u = re.sub(r"\s+", "", unit_raw or "").lower().replace("／", "/").replace("·", "/")
    if spec["unit_kind"] == "rate":
        if not u:
            return value, "mm/d", True
        if "cm" in u or "厘米" in u:
            return value * 10.0, "mm/d", False
        if u in ("m/d", "米/天", "米/日"):
            return value * 1000.0, "mm/d", False
        return value, "mm/d", False
    # 长度类：默认按 mm；明确写 cm/m 才换算
    if not u:
        return value, "mm", True
    if "cm" in u or "厘米" in u:
        return value * 10.0, "mm", False
    if u == "m" or "米" in u:
        return value * 1000.0, "mm", False
    return value, "mm", False


def _distance(a: dict, b: dict) -> float:
    # 以文字块高度做归一化，适应不同分辨率截图
    scale = max(18.0, min(a["h"], b["h"]))
    dx = (a["cx"] - b["cx"]) / scale
    dy = (a["cy"] - b["cy"]) / scale
    # 同一行/列优先
    return math.hypot(dx, dy * 0.85)


def _find_time_token(tokens: list[dict]) -> tuple[str | None, str | None]:
    for tok in tokens:
        iso = extract_datetime(tok["text"])
        if iso:
            return iso, tok["text"]
    return None, None


def _find_point(tokens: list[dict]) -> tuple[str | None, str | None]:
    device_code = re.compile(r"(?:GNSS|INC|NPS|WPE|WPW|NPE|WPS|ZDH|SJJ|CJ)[-_]?[A-Za-z0-9]{1,12}", re.I)
    # 优先抓取明确的设备/测点编号，避免把后面的中文位置描述一起吞进去
    for tok in tokens:
        m = device_code.search(tok["text"])
        if m:
            return m.group(0).strip("-_ ")[:32], tok["text"]
    for tok in tokens:
        m = _POINT_RE.search(tok["text"])
        if not m:
            continue
        raw = m.group(0).strip("：:-_ ")
        raw = re.sub(r"^(测点|监测点|点号|点位)[:：\-_ ]?", "", raw)
        if raw and (re.search(r"[A-Za-z]", raw) or re.search(r"\d", raw)):
            return raw[:32], tok["text"]
    return None, None


def extract_candidates(tokens: list[dict], lines: list[dict], uploaded_at: str) -> list[dict]:
    """从 OCR 文字块中找「指标标签 + 数值 + 单位」候选；只做辅助，需要人工确认。"""
    if not tokens:
        return []
    # 先找出所有含指标关键词的文字块
    alias_tokens: list[tuple[dict, dict, str]] = []
    for tok in tokens:
        spec, alias = _find_metric(tok["text"])
        if spec:
            alias_tokens.append((tok, spec, alias))
    if not alias_tokens:
        return []
    observed_at, time_text = _find_time_token(tokens)
    point_hint, point_text = _find_point(tokens)
    candidates: list[dict] = []
    seen: set[tuple] = set()
    for tok in tokens:
        raw = tok["text"]
        # 跳过明显的日期时间、编号、坐标
        scrubbed = re.sub(r"20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(?:[ T]*\d{1,2}[:：时]\d{2}(?:[:：分]\d{2})?)?", " ", raw)
        scrubbed = re.sub(r"\b\d{8,}\b", " ", scrubbed)
        if not scrubbed.strip():
            continue
        spec_in_token, alias_in_token = _find_metric(raw)
        matches = list(_NUM_UNIT_RE.finditer(scrubbed))
        if not matches:
            continue
        token_metric_used = False
        for m in matches:
            # 同一个含指标名的 OCR 文本块若出现多个数字，只取紧邻指标名称的第一个有效值；
            # 例如“总位移：2mm △Y：-2mm”不能把后面的 Y 分量也当累计位移。
            if spec_in_token is not None and token_metric_used:
                break
            number_text, unit_raw = m.group(1), m.group(2)
            # 排除被粘在编号或数量词里的数字，例如 GNSS-07、1号、3次、2台
            before = scrubbed[m.start() - 1] if m.start() > 0 else ""
            after = scrubbed[m.end()] if m.end() < len(scrubbed) else ""
            if before and ((before.isascii() and before.isalnum()) or before in "-_"):
                continue
            if after and (after.isalnum() or after in "号个次台套点组层条年月日时分秒期类项"):
                continue
            # 菜单/树节点的“(1)”“(3)”是数量，不是读数，例如“降雨量(1)”“深部位移(4)”
            if not unit_raw and before == "(" and after == ")":
                continue
            # 排除 2025、2026 等年份单独出现的数字
            if not unit_raw and re.fullmatch(r"20\d{2}", number_text):
                continue
            spec, alias = spec_in_token, alias_in_token
            if spec is None:
                # 只接受带常见单位的数值，或者离指标标签非常近的纯数字
                ranked = sorted(((_distance(tok, label_tok), label_tok, label_spec, label_alias) for label_tok, label_spec, label_alias in alias_tokens), key=lambda x: x[0])
                if not ranked:
                    continue
                dist, label_tok, label_spec, label_alias = ranked[0]
                unit_recognized = bool(unit_raw)
                if not unit_recognized and dist > 4.2:
                    continue
                if dist > 9.5:
                    continue
                # 标签和数字常在同一张卡片内，纯数字若与标签同处一行之外但距离近也接受
                spec, alias = label_spec, label_alias
                source_label_tok = label_tok
            else:
                source_label_tok = tok
            value = _clean_number(number_text)
            # 过于离谱的读数不当作候选（例如年份、编号被误收）
            if abs(value) > 100000:
                continue
            converted, unit, assumed = _convert_unit(spec, value, unit_raw)
            # rate 指标如果单位只有 mm 而没有 /d，视为单位不完整，提示人工核对
            if spec["unit_kind"] == "rate" and unit_raw and "/" not in unit_raw and "天" not in unit_raw and "日" not in unit_raw:
                assumed = True
            key = (spec["key"], round(converted, 4), tok["i"], m.start())
            if key in seen:
                continue
            seen.add(key)
            confidence = min(tok["score"], source_label_tok["score"])
            raw_text = " / ".join(dict.fromkeys([source_label_tok["text"], tok["text"]]))
            candidates.append(
                {
                    "metric": spec["key"],
                    "metric_label": spec["label"],
                    "value": round(converted, 3),
                    "unit": unit,
                    "raw_value": number_text,
                    "raw_unit": unit_raw,
                    "point_id": point_hint or f"IMG-P{len(candidates) + 1}",
                    "point_name": point_hint or "新截图测点",
                    "observed_at": observed_at or uploaded_at,
                    "time_from_image": bool(observed_at),
                    "confidence": round(float(confidence), 4),
                    "raw_text": raw_text,
                    "unit_assumed": bool(assumed),
                    "needs_review": True,
                }
            )
            if spec_in_token is not None:
                token_metric_used = True
    # 同一指标同一数值、同一位置附近的重复（OCR 重叠框）去重
    dedup: list[dict] = []
    for cand in candidates:
        duplicate = any(
            abs(cand["value"] - d["value"]) < 1e-6 and cand["metric"] == d["metric"] and (not cand["time_from_image"] or not d["time_from_image"])
            for d in dedup
        )
        # 不同测点的同一读数可能合法；但如果没识别出任何测点，视为重复
        if duplicate and cand["point_id"] == "IMG-P1":
            continue
        dedup.append(cand)
    # 重新给无测点的图片一个稳定编号；多于一条时递增
    no_point = [c for c in dedup if c["point_id"].startswith("IMG-P")]
    if not point_hint:
        for idx, c in enumerate(no_point, 1):
            c["point_id"] = "IMG-P1" if len(no_point) == 1 else f"IMG-P{idx}"
            c["point_name"] = "新截图测点"
    for idx, c in enumerate(dedup, 1):
        c["temp_id"] = f"r{idx}"
    return dedup


def _summary(category_label: str, token_count: int, candidates: list[dict], caps: list[str]) -> tuple[str, list[str]]:
    parts = []
    if category_label == "暂未确定页面类型":
        parts.append(f"本机 OCR 共读到 {token_count} 段文字，暂时没有足够特征确定页面类型。")
    else:
        parts.append(f"这张图看起来是「{category_label}」，本机 OCR 共读到 {token_count} 段文字。")
    if caps:
        parts.append("画面里出现了这些线索：" + "、".join(caps[:5]) + "。")
    if candidates:
        labels = list(dict.fromkeys(c["metric_label"] for c in candidates))
        parts.append(f"自动找到了 {len(candidates)} 个可能的读数（{'、'.join(labels)}），已放在下方草稿里，需要你核对后再入库。")
    else:
        parts.append("没有找到足够明确的「指标名称＋数值＋单位」组合，你可以直接查看识别出的全部文字，必要时手工录入。")
    notes = [
        "这是本机 OCR 的自动识别：只读取图片里可见的文字并按规则推断，不理解图片里没有写出的内容。",
        "自动抽取只是草稿，可能受模糊、倾斜、彩色背景影响；请人工核对测点、时间、数值和单位后再保存。",
        "图片只在本机处理，没有上传到华为云或任何外部服务器。",
    ]
    return "".join(parts), notes


def analyze_image(image: Image.Image, uploaded_at: str) -> tuple[dict, Image.Image]:
    """对任意一张图片即时运行本地 OCR、页面线索分析和读数草稿抽取。"""
    prepared, original_size, prepared_size = prepare_image(image)
    tokens, ocr_ms = run_ocr(prepared)
    lines = group_lines(tokens)
    category, category_label, caps = classify_screen(tokens, lines)
    candidates = extract_candidates(tokens, lines, uploaded_at)
    summary, notes = _summary(category_label, len(tokens), candidates, caps)
    avg_conf = round(sum(t["score"] for t in tokens) / len(tokens), 4) if tokens else None
    result = {
        "engine": "RapidOCR 1.4.4 · ONNX Runtime · 本机 CPU 离线识别",
        "engine_short": "本地 OCR",
        "recognition_mode": "local_ocr",
        "privacy": "local_only",
        "original_size": list(original_size),
        "processed_size": list(prepared_size),
        "ocr_ms": round(ocr_ms, 1),
        "token_count": len(tokens),
        "line_count": len(lines),
        "avg_confidence": avg_conf,
        "category": category,
        "category_label": category_label,
        "capabilities": caps,
        "title_guess": lines[0]["text"] if lines else "",
        "summary": summary,
        "limitations": notes,
        "lines": lines,
        "tokens": tokens,
        "candidates": candidates,
    }
    return result, prepared
