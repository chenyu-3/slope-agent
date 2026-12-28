from __future__ import annotations

import re

from . import agent, analytics, llm, local_service, model_config
from . import rules as rule_engine
from .db import Database, dumps, loads, now_iso
from .domain import CONTROL_ZONE, EAST_ZONE, FINAL_AS_OF, LEVEL_META
from .local_vision import LocalVisionError
from .store import get_active_rule, get_local_dates, get_local_snapshots, get_snapshots


GENERAL_SUGGESTIONS = ["今天的数据有什么变化？", "帮我分析一下现在有没有风险", "你能做什么？"]
UPLOAD_SUGGESTIONS = ["帮我识别一张新截图里的读数", "当前预警标准是什么？", "今天的数据有什么变化？"]


def list_conversations(db: Database, limit: int = 30) -> list[dict]:
    rows = db.query("SELECT * FROM chat_conversations ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,))
    out = []
    for row in rows:
        last = db.one("SELECT content, role FROM chat_messages WHERE conversation_id=? ORDER BY id DESC LIMIT 1", (row["id"],))
        item = dict(row)
        preview = (last["content"] if last else "").replace("\n", " ").strip()
        item["preview"] = preview[:56] + ("…" if len(preview) > 56 else "")
        out.append(item)
    return out


def get_conversation(db: Database, conversation_id: int) -> dict:
    row = db.one("SELECT * FROM chat_conversations WHERE id=?", (conversation_id,))
    if not row:
        raise agent.NotFound("找不到这段对话，可能已经被清理。")
    messages = []
    for m in db.query("SELECT * FROM chat_messages WHERE conversation_id=? ORDER BY id", (conversation_id,)):
        item = dict(m)
        item["meta"] = loads(item.pop("meta_json", None), {})
        messages.append(item)
    return {"id": row["id"], "title": row["title"], "created_at": row["created_at"], "updated_at": row["updated_at"], "messages": messages}


def _title_from(message: str, attachment: dict | None) -> str:
    text = re.sub(r"\s+", " ", message or "").strip()
    if text:
        return text[:24] + ("…" if len(text) > 24 else "")
    return "图片识别：" + str((attachment or {}).get("filename") or "新截图")[:18]


def _attachment_reply(analysis: dict) -> tuple[str, dict]:
    an = analysis["analysis"]
    drafts = analysis.get("draft_records", [])
    mode = an.get("recognition_mode") or "local_ocr"
    if mode == "llm_vision":
        where = "只发送给了本机运行的模型进程" if an.get("privacy") == "local_model" else "**截图已发送给你配置的模型服务用于视觉识别**"
        lines = [
            f"我已经用接入的大模型 **{an.get('provider_label', '大模型')} · {an.get('model', '')}** 识别了这张截图，{where}。",
            "",
        ]
    elif mode == "local_fallback":
        lines = [
            "这次**大模型视觉识别没有成功，已自动改用本机 RapidOCR 兜底**。下面的结果来自本机 OCR，准确度可能不如预期。",
            "",
            f"- **失败原因**：{an.get('fallback_reason', '未返回可用结果')}",
            "",
        ]
    else:
        lines = ["我已经在本机用 RapidOCR 识别了这张截图，**原始截图没有上传云端**。", ""]
    lines += [
        f"- **看起来是**：{an.get('category_label', '图片')}",
        f"- **一共读到**：{an.get('token_count', 0)} 段文字，平均把握 {round((an.get('avg_confidence') or 0) * 100)}%",
        f"- **处理用时**：约 {((an.get('total_ms') or 0) / 1000):.1f} 秒",
    ]
    if drafts:
        lines.append(f"- **找到 {len(drafts)} 条可能的读数草稿**：")
        for d in drafts[:8]:
            assumed = "（单位待核对）" if d.get("unit_assumed") else ""
            lines.append(f"  - {d['point_id']} · {d['metric_label']}：**{d['value']} {d['unit']}**{assumed}")
        lines.append("")
        lines.append("这些只是 OCR 草稿，**确认后才会保存到数据**。请点下面的按钮，核对测点、数值和单位；不对的地方可以直接改。")
    else:
        lines.append("")
        others = an.get("other_readings") or []
        if others:
            lines.append(f"没有找到四类可保存边坡指标（累计位移、变化速度、裂缝宽度、降雨量）的标准化草稿，但**另外识别到 {len(others)} 条其他监测项**：")
            for o in others[:10]:
                subject = " · ".join(x for x in [o.get("point_id"), o.get("point_name")] if x)
                lines.append(f"  - {o.get('metric_label')}：**{o.get('value')} {o.get('unit') or '未标注'}**{('（' + subject + '）') if subject else ''}")
            lines.append("")
            lines.append("这些其他指标目前只供查看，不会自动加入可保存草稿。点下面按钮可以查看全部识别文字；如需保存，请手动补录四类边坡指标之一。")
        else:
            lines.append("没有自动找到足够明确的“指标名称＋数值＋单位”。你可以点下面按钮查看识别出的全部文字，并手动补录读数。")
    action = {"type": "open_local", "id": analysis["id"], "label": "去核对并保存识别结果 →"}
    meta = {"intent": "image_analysis", "action": action, "suggestions": [], "local_analysis_id": analysis["id"], "analysis_engine": mode}
    if mode == "llm_vision":
        meta["vision_model"] = an.get("model", "")
        meta["provider_label"] = an.get("provider_label", "")
        meta["vision_privacy"] = an.get("privacy", "")
    if mode == "local_fallback":
        meta["analysis_fallback_reason"] = an.get("fallback_reason", "")
    return "\n".join(lines), meta


def _generate_reply(db: Database, message: str, attachment: dict | None) -> tuple[str, dict]:
    # 1) 带图片：按已保存设置使用大模型视觉或本机 OCR，再回复。
    if attachment:
        try:
            analysis = local_service.analyze_upload(db, attachment.get("filename", "截图.png"), attachment.get("data_url", ""))
        except (agent.AgentError, LocalVisionError) as exc:
            return f"这张图片暂时没能识别：{exc}\n\n请换成清晰的 PNG、JPG、WebP 或 BMP 截图（不超过 8 MB）再试。", {"intent": "image_error", "suggestions": UPLOAD_SUGGESTIONS}
        content, meta = _attachment_reply(analysis)
        meta["image_url"] = analysis["image_url"]
        return content, meta

    raw = (message or "").strip()
    text = re.sub(r"\s+", " ", raw).lower()
    rules = get_active_rule(db)
    version = rules.get("version", "v1")
    has_sim = db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='simulated_replay'") > 0
    model_status = model_config.public_status()
    vision_on = bool(model_status.get("vision_active"))
    vision_name = f"{model_status.get('provider_label', '大模型')} · {model_status.get('model', '')}"

    # 2) 寒暄 / 感谢
    if re.fullmatch(r"(你好|您好|嗨|hi|hello|嗨喽|在吗|早上好|下午好|晚上好)[!！。.？? ]*", text):
        image_sentence = (
            f"当前已开启**大模型视觉识别**（{vision_name}）：你上传截图后，原始图片会发送给该模型服务识别，然后再整理成可核对的读数草稿。"
            if vision_on else "图片只在本机识别，不会上传云端。"
        )
        return (
            "你好！我是 **边坡智析 AI 助手**，可以陪你看懂边坡监测截图、查数据、分析变化，也能解释风险和预警标准。\n\n"
            f"你可以直接问我问题，或者点击输入框左边的回形针上传一张新截图。{image_sentence}",
            {"intent": "greeting", "suggestions": GENERAL_SUGGESTIONS},
        )
    if re.search(r"谢谢|感谢|多谢|太好了|厉害", text) and len(text) <= 20:
        return "不客气！还想看哪部分，直接说就行。", {"intent": "thanks", "suggestions": ["今天的数据有什么变化？", "帮我分析一下现在有没有风险"]}

    # 3) 能力 / 使用帮助
    if re.search(r"你能做什么|你会什么|怎么用|如何使用|使用说明|帮助|你是谁|能干嘛|有什么功能", text):
        vision_bullet = (
            f"- **看懂截图**：上传或粘贴截图，当前由已接入的视觉大模型 **{vision_name}** 识别（原图会发给该模型），再整理成可核对的读数草稿。\n"
            if vision_on else "- **看懂截图**：上传、拖入或粘贴一张监测软件截图，我在本机识别文字，并整理成可核对的读数草稿。\n"
        )
        return (
            "我可以帮你做这些事：\n\n"
            + vision_bullet +
            "- **查看数据**：告诉你现在有多少条数据、分别来自哪里。\n"
            "- **分析趋势**：说明位移怎么变、变化多快，并和稳定区域比较。\n"
            "- **判断风险**：按当前预警标准给出提醒等级、依据和建议。\n"
            "- **解释改进**：为什么会出现误报，以及怎样通过你的反馈改进预警标准。\n\n"
            "小提示：点击输入框左边的回形针可以上传新截图。所有预警只是教学演示，真实决策需由专业人员负责。",
            {"intent": "capability", "action": {"type": "navigate", "page": "interfaces", "label": "去上传截图 →"}, "suggestions": ["现在有多少条数据？", "当前预警标准是什么？", "为什么会有误报？"]},
        )

    # 4) 上传截图 / 识图说明
    if re.search(r"上传|粘贴|拖入|拖拽|图片|截图|识图|ocr|新图|新截图", text) and not re.search(r"有没有风险|风险大不大|分析一下现在|多少条|数据|统计|记录", text):
        upload_tail = (
            f"当前已开启**大模型视觉识别**（{vision_name}）：原始截图会发送给该模型服务识别，文字回答也由大模型组织；识别草稿仍必须由你核对确认。"
            if vision_on else "支持 PNG、JPG、WebP、BMP，最大 8 MB。**全程在本机 OCR，不上传云端，也不用华为云。**"
        )
        return (
            "可以，上传新截图很简单：\n\n"
            "1. 打开左侧的 **看懂界面**；\n"
            "2. 在顶部「上传新截图」区域，点击选择图片，或把图片拖进去，也可以直接 `Ctrl+V` 粘贴；\n"
            "3. 等几秒钟，识图工具会读出图片里的文字并整理可能的读数草稿；\n"
            "4. 你核对、修改后点保存，读数才会进入「查看数据」。\n\n"
            + upload_tail + " 在聊天框直接点回形针发图给我也可以。",
            {"intent": "upload_help", "action": {"type": "navigate", "page": "interfaces", "label": "去上传截图 →"}, "suggestions": ["你能做什么？", "当前预警标准是什么？"]},
        )

    # 5) 误报 / 反馈改进
    if re.search(r"误报|改进|优化|学习|为什么会报错|v2|变聪明|反馈", text):
        if not has_sim:
            return (
                "当前项目是空白状态，还没有可分析的连续观测或误报反馈记录。\n\n"
                "预警标准 **v1** 的判定方式是“一次读数超过预警线就提醒”，所以单次突然升高确实可能造成误报。后续如果你上传并确认了连续读数、运行风险分析并对一次误报提交反馈，系统可以据此提出改进规则建议（例如连续多次达标才提醒、多个传感器互相印证），并经过回测和人工批准后才启用。\n\n"
                "现在可以先上传截图、核对并保存读数。",
                {"intent": "optimization", "action": {"type": "navigate", "page": "interfaces", "label": "去上传截图 →"}, "suggestions": ["怎么上传截图？", "当前预警标准是什么？"]},
            )
        if version != "v1":
            return (
                f"现在已经启用改进版 **{version}**。它是根据一次“误报”反馈得到的：\n\n"
                "- 同一测点要**连续 2 次**都超过预警线才提醒，偶尔一次不算；\n"
                "- 橙色、红色提醒还需要**同区域另一种传感器也异常**，互相印证；\n"
                "- 数值门槛没有提高。回放中误报从 1 次降到 0 次，真实的多源异常仍然能报出来。\n\n"
                "你可以在「处理与改进」查看当时的改进建议和回测结果。",
                {"intent": "optimization", "action": {"type": "navigate", "page": "work", "label": "查看改进记录 →"}, "suggestions": ["今天的数据有什么变化？", "什么是一次异常读数？"]},
            )
        return (
            f"当前使用的是初始标准 **{version}**：只要一次读数超过预警线就会提醒，所以一次突然升高的读数可能造成误报。\n\n"
            "想亲眼看看它怎样变聪明，可以这样做：\n\n"
            "1. 打开 **智能分析**，选「情况二：一次异常读数」，点「开始分析」；\n"
            "2. 页面会给出黄色提醒，同时提示这次读数可能只是突然跳动。点「同意并生成处理工单」；\n"
            "3. 在反馈里选择「误报了」，原因填“一次读数突然升高”，提交；\n"
            "4. 系统会提出改进建议 v2，并用三个案例回测：误报 1→0，真实异常仍能报出；\n"
            "5. 你同意后 v2 才会生效。",
            {"intent": "optimization", "action": {"type": "navigate", "page": "decision", "label": "去试一次异常读数 →"}, "suggestions": ["当前预警标准是什么？", "你能做什么？"]},
        )

    # 6) 风险分析：实际调用现有 Agent 运行一次
    if re.search(r"风险|预警|危险|安全吗|安不安全|异常吗|有没有事|会不会滑坡|研判|分析一下现在|现在怎么样|告警", text) and not re.search(r"预警标准|阈值|门槛|预警线|颜色|什么情况.*提醒|标准是什么", text):
        local_snapshots = get_local_snapshots(db, rules) if not has_sim else []
        if not has_sim and not local_snapshots:
            return (
                "当前还没有可分析的已确认监测读数，所以我不会给出风险或预警结论。\n\n"
                "请先上传带有累计位移读数的截图，并在草稿中核对后保存。确认后的读数会进入趋势与风险分析；只有单张截图时只能做单次阈值对照，不能代替连续监测判断。",
                {"intent": "risk_no_data", "action": {"type": "navigate", "page": "interfaces", "label": "去上传截图 →"}, "suggestions": ["怎么上传截图？", "当前预警标准是什么？", "现在有多少条数据？"]},
            )
        if has_sim:
            run = agent.run_assessment(db, as_of=FINAL_AS_OF, zone=EAST_ZONE, goal="用户通过对话提问：分析东帮示范坡面有没有风险")
        else:
            run = agent.run_assessment(db, goal="用户通过对话提问：基于已确认识图读数分析有没有风险")
        result = run["result"]
        zr = result["zone_result"]
        recos = result.get("recommendations", [])[:3]
        level = run["risk_level"]
        if result.get("source_kind") == "local_image_ocr":
            lines = [f"我基于你上传并人工确认的截图读数，按当前预警标准 **{version}** 分析了一遍（截至 {result.get('as_of', '')[:16].replace('T', ' ')}）。", ""]
        else:
            lines = [f"我按当前预警标准 **{version}** 帮你分析了一遍（截至 {FINAL_AS_OF[:10]} 08:00，属于教学演示数据）。", ""]
        if level in ("yellow", "orange", "red"):
            lines.append(f"**结论：{zr['zone']} · {LEVEL_META[level]['label']}。**")
            lines.append("")
            lines.append(result.get("summary", ""))
            if recos:
                lines.append("")
                lines.append("建议这样处理：")
                for i, r in enumerate(recos, 1):
                    lines.append(f"{i}. {r}")
            lines.append("")
            lines.append("我可以给出建议，但**不会自己发通知或控制设备**。是否生成处理工单，由你在结果页点击确认。")
        else:
            lines.append(f"**结论：{LEVEL_META[level]['label']}。**")
            lines.append("")
            lines.append(result.get("summary", ""))
        return "\n".join(lines), {"intent": "risk_assessment", "action": {"type": "open_run", "id": run["id"], "label": "查看完整风险卡与依据 →"}, "suggestions": ["为什么会有误报？", "当前预警标准是什么？"], "run_id": run["id"]}

    # 7) 当前预警标准
    if re.search(r"预警标准|阈值|门槛|预警线|红黄蓝|颜色.*意思|什么情况.*提醒|标准是什么", text):
        cum, rate = rules["cumulative_thresholds_mm"], rules["rate_thresholds_mm_per_day"]
        mode = "连续多次达标才提醒（橙/红还需多个传感器印证）" if rules.get("persistence", {}).get("enabled") else "一次读数超线就提醒"
        return (
            f"现在使用的是 **{version}** 版教学演示标准，判定方式是：**{mode}**。\n\n"
            "| 提醒颜色 | 累计位移达到 | 一天变化达到 |\n|---|---:|---:|\n"
            f"| 🔵 蓝色提醒 | {cum['blue']} mm | {rate['blue']} mm/天 |\n"
            f"| 🟡 黄色提醒 | {cum['yellow']} mm | {rate['yellow']} mm/天 |\n"
            f"| 🟠 橙色提醒 | {cum['orange']} mm | {rate['orange']} mm/天 |\n"
            f"| 🔴 红色提醒 | {cum['red']} mm | {rate['red']} mm/天 |\n\n"
            "累计位移是“总共移动了多少毫米”，一天变化是“最近一天移动了多少毫米”。任一指标达到对应数值，就给出该颜色的提醒。**这是教学标准，不是矿山正式规定。**",
            {"intent": "threshold", "action": {"type": "navigate", "page": "overview", "label": "回到工作台看标准详情 →"}, "suggestions": ["帮我分析一下现在有没有风险", "为什么会有误报？"]},
        )

    # 8) 趋势 / 比较
    if re.search(r"趋势|变化|位移|曲线|速率|速度|比较|对比|对照|走势|稳定吗|发展", text):
        if not has_sim:
            local_snapshots = get_local_snapshots(db, rules)
            if not local_snapshots:
                return (
                    "当前还没有已确认的累计位移读数，所以无法给出趋势结论。\n\n"
                    "请先上传包含累计位移读数的截图，在草稿中核对并确认。同一测点至少需要两次不同时间的已确认读数，才能计算变化速度和判断走势；只有一次读数时只能查看当前值并对照预警线。",
                    {"intent": "trend_no_data", "action": {"type": "navigate", "page": "interfaces", "label": "去上传截图 →"}, "suggestions": ["怎么上传截图？", "现在有多少条数据？", "当前预警标准是什么？"]},
                )
            latest_date = get_local_dates(db)[-1]
            lines = [f"根据你上传并人工确认的截图读数（最新到 {latest_date[:16].replace('T', ' ')}，预警标准 {version}）：", ""]
            for s in local_snapshots[:10]:
                if s.get("last_delta") is None:
                    lines.append(f"- **{s['point_name']}（{s['point_id']}）**：已确认累计位移 **{s['latest_value']} mm**；目前只有 1 次读数，暂时算不出变化速度。")
                else:
                    lines.append(f"- **{s['point_name']}（{s['point_id']}）**：最新累计位移 **{s['latest_value']} mm**，比上次 **{s['last_delta']:+.2f} mm**，按实际间隔折算日变化 **{s['last_rate']:+.2f} mm/天**。")
            lines += ["", "这些数字来自你确认的截图读数，可能受识图准确性和采样间隔影响；单次或少量读数不能替代连续专业监测。打开「看趋势」可以看曲线、阈值和逐点判断。"]
            return "\n".join(lines), {"intent": "trend", "action": {"type": "navigate", "page": "trend", "label": "打开趋势页看曲线 →"}, "suggestions": ["帮我分析一下现在有没有风险", "当前预警标准是什么？"]}
        snapshots = get_snapshots(db, FINAL_AS_OF, rules)
        if not snapshots:
            return (
                "当前没有可用于趋势分析的连续观测序列，预置的教学仿真数据已经移除，所以我不能凭空画出变化曲线或给出趋势结论。\n\n"
                "你可以先上传并确认截图中的读数；如果你连续保存了同一测点的多期读数，可以在「查看数据」里核对。当前自动趋势和风险分析只对连续监测序列开放，单张截图草稿需要先人工确认。",
                {"intent": "trend_no_data", "action": {"type": "navigate", "page": "interfaces", "label": "去上传截图 →"}, "suggestions": ["怎么上传截图？", "现在有多少条数据？", "当前预警标准是什么？"]},
            )
        lookup = {s["point_id"]: s for s in snapshots}
        g, inc, ctrl_g = lookup.get("GNSS-01"), lookup.get("INC-01"), lookup.get("GNSS-02")
        comp = analytics.build_comparison(snapshots, EAST_ZONE, CONTROL_ZONE)
        lines = [f"根据当前教学演示数据（截至 {FINAL_AS_OF[:10]} 08:00，预警标准 {version}）：", ""]
        if g and inc:
            lines += [
                f"- **东帮 GNSS-01（地表）**：累计位移 **{g['latest_value']} mm**，比上次 **+{g['last_delta']} mm**，最近一天变化 **{g['last_rate']} mm/天**，近 4 次平均约 **{g['regression_rate_recent']} mm/天**，说明变化在加快。",
                f"- **东帮 INC-01（深部）**：累计位移 **{inc['latest_value']} mm**，最近一天变化 **{inc['last_rate']} mm/天**，和地表测点同向变化。",
            ]
        if ctrl_g and comp.get("control_mean_rate") is not None:
            lines.append(f"- **北帮稳定对照区**：平均一天变化 **{comp['control_mean_rate']:.2f} mm**，远小于东帮的 **{comp['target_mean_rate']:.2f} mm**，说明东帮的变化不是整个区域一起发生的。")
        lines += ["", "想看完整曲线，可以打开「看趋势」；这些都是教学演示数据，不是真实矿山监测结果。"]
        return "\n".join(lines), {"intent": "trend", "action": {"type": "navigate", "page": "trend", "label": "打开趋势页看曲线 →"}, "suggestions": ["帮我分析一下现在有没有风险", "当前预警标准是什么？"]}

    # 9) 数据统计
    if re.search(r"数据|多少条|观测|统计|记录|本机识图|识图记录", text):
        st = {
            "total": db.scalar("SELECT COUNT(*) FROM observations"),
            "screens": db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='screenshot_extraction'"),
            "sim": db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='simulated_replay'"),
            "local": db.scalar("SELECT COUNT(*) FROM observations WHERE source_kind='local_image_ocr'"),
            "analyses": db.scalar("SELECT COUNT(*) FROM live_analyses WHERE status!='discarded'"),
        }
        if st["total"] == 0:
            content = (
                "现在库里还没有任何观测数据，项目处于空白状态；没有预置截图或教学仿真数据。\n\n"
                f"目前有 {st['analyses']} 次识图记录（含待核对草稿）。上传新截图并经你核对确认后，读数才会出现在「查看数据」中。"
            )
        else:
            parts = [f"现在库里一共有 **{st['total']} 条读数**，来源如下：", ""]
            if st["local"]:
                parts.append(f"- **{st['local']} 条**是你上传新截图、经识图工具识别并人工确认的读数。")
            if st["sim"] and has_sim:
                parts.append(f"- **{st['sim']} 条**是连续趋势/风险分析使用的教学序列。")
            if st["screens"]:
                parts.append(f"- **{st['screens']} 条**是界面截图中的原始读数。")
            parts += ["", f"目前共有 {st['analyses']} 次识图记录。你可以打开「查看数据」筛选、搜索和下载表格。"]
            content = "\n".join(parts)
        return content, {"intent": "data_summary", "action": {"type": "navigate", "page": "data", "label": "打开数据页 →"}, "suggestions": ["今天的数据有什么变化？", "帮我识别一张新截图里的读数"]}

    # 10) 平稳/问候之外的兜底
    return (
        "这个问题我暂时没有把握回答。作为课程里的本地助手，我最擅长这些：\n\n"
        + ("- 上传或粘贴一张新截图，我让已接入的视觉大模型识别文字和读数；\n" if vision_on else "- 上传或粘贴一张新截图，我帮你在本机识别文字和读数；\n") +
        "- 告诉我“今天的数据有什么变化”，我帮你读趋势；\n"
        "- 问我“现在有没有风险”，我按预警标准分析并给出建议；\n"
        "- 问我“为什么会有误报”，我解释预警标准怎样改进。\n\n"
        "你可以换一种更具体的问法，或者直接点下面的问题试试。",
        {"intent": "fallback", "suggestions": GENERAL_SUGGESTIONS, "action": {"type": "navigate", "page": "overview", "label": "打开工作台总览 →"}},
    )


def send_message(db: Database, conversation_id: int | None, message: str, attachment: dict | None = None) -> dict:
    message = (message or "").strip()
    if len(message) > 2000:
        raise agent.AgentError("这条消息太长了，请控制在 2000 个字以内。")
    if not message and not attachment:
        raise agent.AgentError("请输入想说的话，或者先添加一张截图。")
    now = now_iso()
    created = False
    if conversation_id is None:
        title = _title_from(message, attachment)
        conversation_id = db.insert("chat_conversations", {"title": title, "created_at": now, "updated_at": now})
        created = True
    else:
        row = db.one("SELECT id FROM chat_conversations WHERE id=?", (conversation_id,))
        if not row:
            raise agent.NotFound("找不到这段对话，请新建一个对话。")
    reply, meta = _generate_reply(db, message, attachment)
    meta.setdefault("engine", "local_rule")
    # 大模型视觉识图成功时，模型已经完成了图片识别，直接用基于该结果生成的回答，不再做第二次文本改写。
    if meta.get("analysis_engine") == "llm_vision" and meta.get("intent") != "image_error":
        meta["engine"] = "llm_vision"
        meta["model"] = meta.get("vision_model", "")
    # 其他情况若配置并启用了 OpenAI 兼容大模型：只把已核验的草稿/说明、对话历史、用户文字交给模型润色。
    # 在“本机 OCR”模式下原始截图不发送；启用“大模型视觉”时原始截图仅用于上面那一次视觉识读调用。
    elif model_config.public_status().get("active") and meta.get("intent") != "image_error":
        try:
            settings = model_config.get_settings()
            history_rows = db.query("SELECT role, content FROM chat_messages WHERE conversation_id=? ORDER BY id DESC LIMIT 8", (conversation_id,))
            history = [{"role": row["role"], "content": row["content"]} for row in reversed(history_rows)]
            display_for_llm = message or "请帮我识别这张截图"
            enhanced = llm.rewrite_chat_reply(settings, history, display_for_llm, reply, meta.get("intent", "fallback"))
            reply = enhanced
            meta["engine"] = "llm"
            meta["model"] = settings.get("model", "")
            meta["provider_label"] = model_config.friendly_provider_name(settings.get("base_url", ""))
            if meta.get("intent") == "fallback":
                meta.pop("action", None)
        except llm.ModelError as exc:
            meta["engine"] = "local_fallback"
            meta["fallback_reason"] = str(exc)
        except Exception:  # noqa: BLE001 - 任何模型适配异常都不能中断本地可用回答
            meta["engine"] = "local_fallback"
            meta["fallback_reason"] = "大模型调用出现异常，已自动改用本地规则回答。"
    user_meta: dict = {}
    if attachment:
        fname = str(attachment.get("filename") or "截图.png")[:120]
        user_meta["attachment"] = {"filename": fname}
        if meta.get("image_url"):
            user_meta["attachment"]["image_url"] = meta["image_url"]
        # assistant meta 中的内部预览地址不必重复保留
        meta.pop("image_url", None)
    display = message or "请帮我识别这张截图"
    db.insert("chat_messages", {"conversation_id": conversation_id, "role": "user", "content": display, "meta_json": dumps(user_meta), "created_at": now})
    db.insert("chat_messages", {"conversation_id": conversation_id, "role": "assistant", "content": reply, "meta_json": dumps(meta), "created_at": now_iso()})
    db.execute("UPDATE chat_conversations SET updated_at=? WHERE id=?", (now_iso(), conversation_id))
    return {"conversation": get_conversation(db, conversation_id), "created": created}
