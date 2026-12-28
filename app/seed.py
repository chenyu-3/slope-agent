from __future__ import annotations

import shutil
from pathlib import Path

from . import config
from .db import Database, now_iso
from .store import seed_baseline_rule


def reset_demo(db: Database | None = None) -> dict:
    """清空全部业务数据，建立空白项目数据库。

    不写入任何预置截图、截图分析、示例测点、教学仿真观测、工单或对话。
    只保留运行所需的默认预警标准配置（这是规则参数，不是业务数据）。
    模型设置与 API Key 保存在本机配置文件，不受数据库清空影响。
    """
    db = db or Database()
    path = db.path
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        if candidate.exists():
            candidate.unlink()
    # 清空对应的本机识图上传目录；临时测试数据库使用独立目录。
    uploads = config.UPLOADS_DIR if path.resolve() == config.DB_PATH.resolve() else path.parent / ("uploads_" + path.stem)
    if uploads.exists():
        shutil.rmtree(uploads, ignore_errors=True)
    uploads.mkdir(parents=True, exist_ok=True)
    db.initialize()
    seed_baseline_rule(db)
    return {
        "ok": True,
        "message": "已清空全部业务数据，项目处于空白状态",
        "evidence": db.scalar("SELECT COUNT(*) FROM evidence"),
        "observations": db.scalar("SELECT COUNT(*) FROM observations"),
        "created_at": now_iso(),
    }
