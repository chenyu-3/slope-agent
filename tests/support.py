"""测试专用夹具。

运行中的项目已不再包含预置截图或教学仿真数据；只有这里在内存/临时测试库中
临时生成占位图，用来回归旧的分析、趋势与规则引擎测试。占位图不会放回产品数据目录。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image, ImageDraw

from app import config
from app.catalog import get_evidence_meta
from app.perception import analyze_all
from app.seed import reset_demo
from app.store import seed_demo_reference_data

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_EVIDENCE_DIR = config.DATA_DIR / "_fixture_evidence"


def reset_demo_fixture(db) -> dict:
    """在**显式调用**的测试中构造旧演示夹具；产品启动/重置不会调用此函数。"""
    reset_demo(db)
    config.EVIDENCE_DIR = FIXTURE_EVIDENCE_DIR
    FIXTURE_EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    for meta in get_evidence_meta():
        image_path = FIXTURE_EVIDENCE_DIR / meta["filename"]
        if not image_path.exists():
            # 占位图：不保留、不复制原论文截图，仅用于旧引擎测试读取文件字节。
            img = Image.new("RGB", (160, 90), "#e8f2f6")
            draw = ImageDraw.Draw(img)
            draw.rectangle((8, 8, 151, 81), outline="#0d9488", width=3)
            draw.text((18, 32), "TEST FIXTURE", fill="#164e63")
            img.save(image_path, "JPEG", quality=82)
        data = dict(meta)
        data.update(
            {
                "status": "pending",
                "analysis_json": None,
                "analysis_mode": None,
                "analyzed_at": None,
                "sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
            }
        )
        db.insert("evidence", data)
    seed_demo_reference_data(db)
    results = analyze_all(db, force_offline=True)
    return {
        "ok": True,
        "message": "测试夹具已建立",
        "evidence": len(results),
        "observations": db.scalar("SELECT COUNT(*) FROM observations"),
    }
