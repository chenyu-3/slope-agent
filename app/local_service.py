from __future__ import annotations

import base64
import binascii
import hashlib
import io
import math
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from . import config, llm, llm_vision, model_config
from .agent import AgentError, Conflict, NotFound
from .db import TZ, Database, dumps, loads, now_iso
from .domain import LEVEL_META, LEVELS
from .local_vision import LocalVisionError, analyze_image
from .store import get_active_rule


METRIC_INFO = {
    "cumulative_displacement_mm": {"label": "累计位移", "unit": "mm", "rule_metric": "cumulative"},
    "displacement_rate_mm_per_day": {"label": "变化速度", "unit": "mm/d", "rule_metric": "rate"},
    "crack_width_mm": {"label": "裂缝宽度", "unit": "mm", "rule_metric": None},
    "rainfall_mm": {"label": "降雨量", "unit": "mm", "rule_metric": None},
}
ALLOWED_FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "BMP": "image/bmp"}
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def uploads_dir(db: Database) -> Path:
    if db.path.resolve() == config.DB_PATH.resolve():
        return config.UPLOADS_DIR
    return db.path.parent / ("uploads_" + db.path.stem)


def _decode_data_url(data_url: str) -> bytes:
    if not isinstance(data_url, str) or not data_url.startswith("data:image/"):
        raise AgentError("请选择一张 PNG、JPG、WebP 或 BMP 图片。")
    try:
        header, payload = data_url.split(",", 1)
    except ValueError as exc:
        raise AgentError("图片数据格式不正确，请重新选择图片。") from exc
    if ";base64" not in header:
        raise AgentError("图片需要以 base64 data URL 上传。")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AgentError("图片数据解码失败，请重新选择图片。") from exc
    if not raw:
        raise AgentError("图片是空的，请重新选择。")
    if len(raw) > config.MAX_UPLOAD_BYTES:
        raise AgentError(f"图片太大了（{len(raw) / 1024 / 1024:.1f} MB），请压缩到 {config.MAX_UPLOAD_BYTES // 1024 // 1024} MB 以内。")
    return raw


def analyze_upload(db: Database, original_filename: str, data_url: str) -> dict:
    """接收上传的图片：按用户设置使用本机 OCR 或大模型视觉，保存原图和待核对草稿。"""
    raw = _decode_data_url(data_url)
    filename = Path(str(original_filename or "截图.png")).name[:120] or "截图.png"
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            fmt = (opened.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise AgentError("只支持 PNG、JPG、WebP、BMP 格式的图片。")
            opened.seek(0)
            image = ImageOps.exif_transpose(opened)
            # 强制读取一遍，尽早发现损坏图片
            image.load()
    except AgentError:
        raise
    except UnidentifiedImageError as exc:
        raise AgentError("无法读取这张图片，它可能不是有效图片或文件已损坏。") from exc
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise AgentError("图片尺寸异常或文件已损坏，请换一张截图再试。") from exc
    if image.width < 30 or image.height < 30:
        raise AgentError("图片太小，无法识别；请上传完整的软件界面截图。")
    if image.width * image.height > 45_000_000:
        raise AgentError("图片像素太大，请裁剪界面区域或缩小到 2000 万像素以内。")
    started = time.perf_counter()
    uploaded_at = now_iso()
    status = model_config.public_status()
    use_vision = bool(status.get("vision_active"))
    result = None
    prepared = None
    vision_error = ""
    if use_vision:
        try:
            settings = model_config.get_settings()
            result, prepared = llm_vision.analyze_image_with_llm(
                image,
                settings,
                uploaded_at,
                provider_label=status.get("provider_label", ""),
                local_endpoint=bool(status.get("local_endpoint")),
            )
        except llm.ModelError as exc:
            vision_error = str(exc)
        except Exception:  # noqa: BLE001 - 大模型视觉适配异常时继续尝试本机兜底
            vision_error = "大模型视觉识读适配出现异常。"
    if result is None:
        try:
            result, prepared = analyze_image(image, uploaded_at)
        except LocalVisionError as exc:
            if use_vision:
                raise AgentError(f"大模型识图失败：{vision_error or '未返回可用结果'}；本机 OCR 兜底也不可用：{exc}") from exc
            raise AgentError(str(exc)) from exc
        if use_vision:
            reason = vision_error or "未返回可用结果"
            result["recognition_mode"] = "local_fallback"
            result["requested_engine"] = "llm_vision"
            result["engine_short"] = "本机 OCR 兜底"
            result["privacy"] = "local_only"
            result["fallback_reason"] = reason
            result["summary"] = f"大模型识图这次没有成功，已自动改用本机 OCR 兜底。{result.get('summary', '')}"
            result["limitations"] = [
                f"你选择了大模型视觉识别，但这次调用失败：{reason} 以下结果来自本机 RapidOCR，图片没有被大模型成功识别处理。"
            ] + list(result.get("limitations", []))
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    uid = uuid.uuid4().hex[:10]
    code = f"LOCAL-{datetime.now(TZ).strftime('%Y%m%d-%H%M%S')}-{uid[:3].upper()}"
    stored_filename = f"{uid}.png"
    directory = uploads_dir(db)
    directory.mkdir(parents=True, exist_ok=True)
    prepared.save(directory / stored_filename, "PNG", optimize=True)
    digest = hashlib.sha256(raw).hexdigest()
    result.update(
        {
            "code": code,
            "original_filename": filename,
            "stored_filename": stored_filename,
            "mime_type": ALLOWED_FORMATS[fmt],
            "sha256": digest,
            "uploaded_at": uploaded_at,
            "total_ms": round(elapsed_ms, 1),
            "image_url": f"/api/local/images/{stored_filename}",
        }
    )
    analysis_id = db.insert(
        "live_analyses",
        {
            "code": code,
            "original_filename": filename,
            "stored_filename": stored_filename,
            "mime_type": ALLOWED_FORMATS[fmt],
            "sha256": digest,
            "width": int(result["processed_size"][0]),
            "height": int(result["processed_size"][1]),
            "engine": result["engine"],
            "elapsed_ms": round(elapsed_ms, 1),
            "token_count": int(result["token_count"]),
            "avg_confidence": result.get("avg_confidence"),
            "result_json": dumps(result),
            "status": "needs_review",
            "confirmed_count": 0,
            "created_at": uploaded_at,
            "confirmed_at": None,
        },
    )
    return get_local_analysis(db, analysis_id)


def _rule_checks(records: list[dict], rules: dict) -> list[dict]:
    """给已确认的本机读数一个‘按当前预警标准初看’提示，不作为正式预警。"""
    checks = []
    cum, rate = rules.get("cumulative_thresholds_mm", {}), rules.get("rate_thresholds_mm_per_day", {})
    for rec in records:
        info = METRIC_INFO.get(rec["metric"], {})
        kind = info.get("rule_metric")
        thresholds = cum if kind == "cumulative" else rate if kind == "rate" else None
        if not thresholds:
            continue
        level, threshold = "none", None
        for candidate in ["blue", "yellow", "orange", "red"]:
            t = thresholds.get(candidate)
            if t is not None and float(rec["value"]) >= float(t):
                level, threshold = candidate, float(t)
        checks.append(
            {
                "record_id": rec["id"],
                "point_id": rec["point_id"],
                "metric": rec["metric"],
                "metric_label": info.get("label", rec["metric"]),
                "value": rec["value"],
                "unit": rec["unit"],
                "level": level,
                "label": LEVEL_META[level]["label"] if level in LEVEL_META else level,
                "threshold": threshold,
                "rule_version": rules.get("version"),
                "note": "这只是按单张截图的读数做的初步对照，不代替连续观测和规则引擎的正式判断。",
            }
        )
    return checks


def get_local_analysis(db: Database, analysis_id: int) -> dict:
    row = db.one("SELECT * FROM live_analyses WHERE id = ?", (analysis_id,))
    if not row or row["status"] == "discarded":
        raise NotFound("找不到这次本机识图记录，可能已经丢弃。")
    result = loads(row.pop("result_json"), {})
    row["analysis"] = result
    row["image_url"] = f"/api/local/images/{row['stored_filename']}"
    records = db.query("SELECT * FROM local_records WHERE analysis_id = ? ORDER BY id", (analysis_id,))
    for rec in records:
        rec["unit_assumed"] = bool(rec.get("unit_assumed"))
    row["records"] = records
    if row["status"] == "needs_review":
        row["draft_records"] = result.get("candidates", [])
        row["rule_checks"] = []
    else:
        row["draft_records"] = []
        row["rule_checks"] = _rule_checks(records, get_active_rule(db))
    return row


def list_local_analyses(db: Database, limit: int = 12) -> list[dict]:
    rows = db.query("SELECT id FROM live_analyses WHERE status != 'discarded' ORDER BY id DESC LIMIT ?", (limit,))
    out = []
    for r in rows:
        item = get_local_analysis(db, r["id"])
        # 列表接口不重复返回很大的 OCR 全量 tokens，点开单条再取即可
        item["analysis"].pop("tokens", None)
        item["analysis"].pop("lines", None)
        out.append(item)
    return out


def _normalize_time(value: str) -> str:
    s = str(value or "").strip()
    if not s:
        raise AgentError("请填写每条读数的测量时间。")
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AgentError("测量时间格式不正确，请重新选择日期和时间。") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    else:
        dt = dt.astimezone(TZ)
    return dt.isoformat(timespec="seconds")


def confirm_analysis(db: Database, analysis_id: int, records: list[dict]) -> dict:
    """把人工核对后的草稿保存：本地读数记录 + 观测表（source_kind=local_image_ocr）。"""
    row = db.one("SELECT * FROM live_analyses WHERE id = ?", (analysis_id,))
    if not row or row["status"] == "discarded":
        raise NotFound("找不到这次本机识图记录。")
    if row["status"] == "confirmed":
        raise Conflict("这次识图结果已经确认保存过，不用重复提交。")
    if not isinstance(records, list) or not records:
        raise AgentError("至少保留一条读数并核对后，才能保存到数据。")
    if len(records) > 50:
        raise AgentError("一次最多保存 50 条读数，请分次上传或删减。")
    now = now_iso()
    clean: list[dict] = []
    for idx, rec in enumerate(records, 1):
        if not isinstance(rec, dict):
            raise AgentError(f"第 {idx} 条读数的格式不正确。")
        metric = str(rec.get("metric", "")).strip()
        if metric not in METRIC_INFO:
            raise AgentError(f"第 {idx} 条读数选择了不支持的指标。")
        try:
            value = float(rec.get("value"))
        except (TypeError, ValueError) as exc:
            raise AgentError(f"第 {idx} 条读数：请填写有效的数字。") from exc
        if not math.isfinite(value) or abs(value) > 1_000_000:
            raise AgentError(f"第 {idx} 条读数：数值不合法，请核对。")
        point_id = str(rec.get("point_id", "")).strip()[:40]
        if not point_id:
            raise AgentError(f"第 {idx} 条读数：请填写测点编号。")
        point_name = str(rec.get("point_name", "") or point_id).strip()[:80] or point_id
        try:
            observed_at = _normalize_time(rec.get("observed_at", ""))
        except AgentError as exc:
            raise AgentError(f"第 {idx} 条读数：{exc}") from exc
        confidence = rec.get("confidence")
        try:
            confidence = None if confidence is None else max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = None
        clean.append(
            {
                "point_id": point_id,
                "point_name": point_name,
                "metric": metric,
                "metric_label": METRIC_INFO[metric]["label"],
                "value": round(value, 4),
                "unit": METRIC_INFO[metric]["unit"],
                "observed_at": observed_at,
                "confidence": confidence,
                "raw_text": str(rec.get("raw_text", "") or "")[:500],
                "unit_assumed": 1 if rec.get("unit_assumed") else 0,
            }
        )
    try:
        with db.connect() as conn:
            for r in clean:
                conn.execute(
                    """
                    INSERT INTO local_records
                    (analysis_id, point_id, point_name, metric, value, unit, observed_at, confidence, raw_text, unit_assumed, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (analysis_id, r["point_id"], r["point_name"], r["metric"], r["value"], r["unit"], r["observed_at"], r["confidence"], r["raw_text"], r["unit_assumed"], now),
                )
                conn.execute(
                    """
                    INSERT INTO observations
                    (point_id, point_name, zone, sensor_type, metric, value, unit, observed_at,
                     source_kind, evidence_id, confidence, quality_flag, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["point_id"], r["point_name"], "截图识图上传", "识图工具识别", r["metric"], r["value"], r["unit"], r["observed_at"],
                        "local_image_ocr", row["code"], r["confidence"], "ocr_confirmed", now,
                    ),
                )
            conn.execute(
                "UPDATE live_analyses SET status='confirmed', confirmed_count=?, confirmed_at=? WHERE id=?",
                (len(clean), now, analysis_id),
            )
    except sqlite3.IntegrityError as exc:
        raise Conflict("有一致性冲突：同一测点、同一指标、同一时间的识图读数已经保存过。请改时间或丢弃重复项后再提交。") from exc
    return get_local_analysis(db, analysis_id)


def discard_analysis(db: Database, analysis_id: int) -> dict:
    row = db.one("SELECT * FROM live_analyses WHERE id = ?", (analysis_id,))
    if not row or row["status"] == "discarded":
        raise NotFound("找不到这次本机识图记录。")
    if row["status"] == "confirmed":
        raise Conflict("这次识图结果已经确认保存，不能直接丢弃。")
    db.execute("UPDATE live_analyses SET status='discarded' WHERE id=?", (analysis_id,))
    try:
        (uploads_dir(db) / row["stored_filename"]).unlink(missing_ok=True)
    except OSError:
        pass
    return {"ok": True, "message": "这次识图草稿已丢弃"}


def get_upload_path(db: Database, stored_filename: str) -> Path:
    row = db.one("SELECT stored_filename FROM live_analyses WHERE stored_filename = ? AND status != 'discarded'", (stored_filename,))
    if not row:
        raise NotFound("图片不存在")
    path = (uploads_dir(db) / Path(stored_filename).name).resolve()
    root = uploads_dir(db).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise NotFound("图片不存在")
    return path
