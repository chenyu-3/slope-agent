from __future__ import annotations

import copy


PAPER_TITLE = (
    "Cloud-based slope risk monitoring and early warning system for open-pit coal mines: "
    "a case study of Zhonglian Runshi"
)
PAPER_CITATION = "Dong X. 等，Scientific Reports 15, 44396 (2025)"
PAPER_DOI_URL = "https://doi.org/10.1038/s41598-025-28190-4"
PAPER_PMC_URL = "https://pmc.ncbi.nlm.nih.gov/articles/PMC12728187/"
TARGET_SYSTEM = "中联润世露天煤矿云端边坡监测预警系统（论文公开的已部署案例）"
LICENSE_NOTE = "CC BY-NC-ND 4.0；仅用于课程非商业分析并署名，不冒充自行开发。"

DISCLAIMER = "教学演示参数，并非矿山安全生产依据；仿真时序不代表任何真实矿山监测结果。"


EVIDENCE = [
    {
        "id": "fig09",
        "title": "图9 监测数据管理服务",
        "short_title": "监测数据管理表",
        "filename": "paper_fig09_data_management.jpg",
        "figure": "Fig. 9",
        "pdf_page": 12,
        "source_url": PAPER_PMC_URL,
        "paper_url": PAPER_DOI_URL,
        "license": LICENSE_NOTE,
        "target_system": TARGET_SYSTEM,
    },
    {
        "id": "fig12",
        "title": "图12 多源数据可视化与点位查询",
        "short_title": "综合可视化与点位查询",
        "filename": "paper_fig12_visualization.jpg",
        "figure": "Fig. 12",
        "pdf_page": 13,
        "source_url": PAPER_PMC_URL,
        "paper_url": PAPER_DOI_URL,
        "license": LICENSE_NOTE,
        "target_system": TARGET_SYSTEM,
    },
    {
        "id": "fig13",
        "title": "图13 预警配置、弹窗与处置记录",
        "short_title": "预警响应与闭环处置",
        "filename": "paper_fig13_alert_management.jpg",
        "figure": "Fig. 13",
        "pdf_page": 14,
        "source_url": PAPER_PMC_URL,
        "paper_url": PAPER_DOI_URL,
        "license": LICENSE_NOTE,
        "target_system": TARGET_SYSTEM,
    },
    {
        "id": "fig08",
        "title": "图8 设备管理服务",
        "short_title": "设备台账与在线状态",
        "filename": "paper_fig08_device_management.jpg",
        "figure": "Fig. 8",
        "pdf_page": 11,
        "source_url": PAPER_PMC_URL,
        "paper_url": PAPER_DOI_URL,
        "license": LICENSE_NOTE,
        "target_system": TARGET_SYSTEM,
    },
]


ANALYSIS_FIXTURES = {
    "fig09": {
        "screen_type": "monitoring_data_table",
        "screen_title": "Data management services —— 监测数据管理",
        "function_summary": "这个页面用来查询、修改和导出各类传感器的监测记录。表格里能看到测量时间、设备、测点编号和名称，以及 X、Y、Z 三个方向的读数。AI 就是从这里学会：表格有哪些列，哪些数字可以从截图中抄下来、整理成可查询的数据。",
        "primary_users": ["地测技术人员", "监测系统管理员"],
        "ui_regions": [
            {"name": "设备类型页签", "description": "GNSS、Crack gauge、Blast vibrometer、Bidirectional inclinometer、Pore water pressure、Multi-point displacement meter、Bolt instrument 等。"},
            {"name": "筛选与工具区", "description": "Measured time 输入框、Search、reset，以及 New、review、Delete、Export 操作。"},
            {"name": "监测数据表", "description": "每行一个测点在某一时刻的一条记录，包含测点标识、位置名称、X/Y/Z 三个监测值和操作列。"},
        ],
        "actions": ["按测量时间检索", "新增或修改记录", "删除记录", "导出数据"],
        "datasets": [
            {
                "name": "地表 GNSS 监测记录",
                "description": "三轴位移分量应按同一测点、同一测量时间组成一个向量，界面原始数值不能直接当成累计位移。",
                "granularity": "测点 × 测量时间",
                "fields": [
                    {"name": "Device name", "meaning": "设备/数据子类名称", "type": "string"},
                    {"name": "Measurement time", "meaning": "测量时间；样例为 2025-08-01 15:00:00", "type": "datetime"},
                    {"name": "Measuring point number", "meaning": "测点唯一编号", "type": "string"},
                    {"name": "Measuring point name", "meaning": "测点位置/帮坡描述，可用于归属坡面区域", "type": "string"},
                    {"name": "Monitoring value X", "meaning": "X 方向监测值；界面未标明单位", "type": "number"},
                    {"name": "Monitoring value Y", "meaning": "Y 方向监测值；界面未标明单位", "type": "number"},
                    {"name": "Monitoring value Z", "meaning": "Z 方向监测值；界面未标明单位", "type": "number"},
                ],
                "notes": "截图未显示数值单位，必须标记为待业务文档确认，不能推测为 mm。",
            }
        ],
        "extracted_records": [
            {"point_id": "65232501969202GN0015", "point_name": "The northern gang of the outer dump +720_WPE7205", "observed_at": "2025-08-01T15:00:00", "device": "GNSS measurement points", "x": 0.8, "y": -1.4, "z": 6.9},
            {"point_id": "65232501969202GN0005", "point_name": "Inner dumping site south gang + 680 _NPS6802", "observed_at": "2025-08-01T15:00:00", "device": "GNSS measurement points", "x": 1.5, "y": -1.4, "z": 0.5},
            {"point_id": "65232501969202GN0041", "point_name": "The West Gang of the Outer Dump + 760_WPW7609", "observed_at": "2025-08-01T15:00:00", "device": "GNSS measurement points", "x": 0.7, "y": -1.9, "z": 0.0},
            {"point_id": "65232501969202GN0002", "point_name": "Inner dump south gang + 680_NPS6801", "observed_at": "2025-08-01T15:00:00", "device": "GNSS measurement points", "x": -0.3, "y": 1.5, "z": 5.1},
            {"point_id": "65232501969202GN0004", "point_name": "Inner dump south gang + 660_NPS6602A", "observed_at": "2025-08-01T15:00:00", "device": "GNSS measurement points", "x": -2.2, "y": -4.1, "z": -1.7},
        ],
        "limitations": ["截图只提供一个测量时刻，不能直接构成趋势。", "三轴分量单位未显示；后续趋势演示使用单独标注的仿真累计位移序列。"],
        "confidence": 0.94,
    },
    "fig12": {
        "screen_type": "visualization_and_point_query",
        "screen_title": "Landslide monitoring and early-warning system —— 多源数据可视化",
        "function_summary": "这个页面把设备状态、雷达文件、实时视频和变化曲线放在同一屏，还能打开某个测点查看它的变化曲线，或切换到去噪、速度、切线角等分析。它帮助值班人员快速看清当前情况，也告诉 AI：页面上有哪些图表和分析工具可以使用。",
        "primary_users": ["监测值班人员", "边坡分析工程师"],
        "ui_regions": [
            {"name": "左侧设备与数据列表", "description": "Device List 可按 All/Online/Offline/Warning 筛选并搜索；Radar Data List 按测量时间列出文件；Live Video Monitoring 按坡面位置筛选视频。"},
            {"name": "中部地图与点位查询", "description": "矿区影像底图上叠加测点；Specific point query 弹窗显示随时间变化的曲线，可下载。"},
            {"name": "右侧专题曲线", "description": "实时裂缝计数据曲线、数据分析页签（Denoising / Velocity / Tangent angle）以及实时视频画面。"},
        ],
        "actions": ["按在线状态筛选设备", "选择测点查看特定点曲线", "查看雷达数据文件", "对曲线做去噪、速度或切线角分析", "查看和识别实时视频"],
        "datasets": [
            {"name": "设备状态列表", "description": "设备类型/编号、测点位置、在线／离线／预警状态。", "granularity": "设备", "fields": [
                {"name": "Device List", "meaning": "设备名称与在线状态", "type": "categorical"},
                {"name": "Online / Offline / Warning", "meaning": "设备状态筛选", "type": "enum"},
            ]},
            {"name": "雷达测量文件", "description": "每次雷达测量的时间、文件名与操作。", "granularity": "雷达 × 测量批次", "fields": [
                {"name": "Measurement time", "meaning": "测量时间", "type": "datetime"},
                {"name": "File name", "meaning": "该次采集的数据文件", "type": "string"},
            ]},
            {"name": "点位查询/裂缝计时序", "description": "以时间曲线展示某测点或裂缝计的变化。", "granularity": "测点 × 时间", "fields": [
                {"name": "time", "meaning": "横轴时间", "type": "datetime"},
                {"name": "displacement / crack-gauge reading", "meaning": "纵轴监测值，弹窗为位移类曲线，右侧为裂缝计曲线", "type": "number"},
            ], "notes": "截图坐标轴小字分辨率有限，离线回放不从曲线像素反推精确数据。"},
            {"name": "曲线分析结果", "description": "去噪后序列、速度、改进切线角等派生特征。", "granularity": "测点 × 时间窗口", "fields": [
                {"name": "Denoising", "meaning": "去噪后的稳定序列", "type": "series"},
                {"name": "Velocity", "meaning": "变形速度类派生量", "type": "series"},
                {"name": "Tangent angle", "meaning": "改进切线角类派生量", "type": "series"},
            ], "notes": "具体算法参数未在界面显示。"},
        ],
        "extracted_records": [
            {"entity_type": "screen_capability", "source_panel": "整屏", "analytic_tools": ["Denoising", "Velocity", "Tangent angle"], "linked_views": ["Device List", "Radar Data List", "Live Video Monitoring", "Specific point query"]}
        ],
        "limitations": ["该截图用于验证界面类型、功能与数据集理解；曲线不适合当作精确数值真值。", "英文标签来自公开论文的部署系统截图。"],
        "confidence": 0.9,
    },
    "fig13": {
        "screen_type": "alert_policy_popup_and_records",
        "screen_title": "预警信息发布、等级响应配置与处置记录",
        "function_summary": "这张图展示了三件事：不同颜色的提醒分别要通知谁；弹出提醒时会显示时间、等级、地点和原因；处理以后还会留下核实情况、处理状态、措施、负责人和原因分析。它让 AI 明白：发出提醒不是结束，还要有人处理并把结果记下来。",
        "primary_users": ["值班调度", "安全管理人员", "地测负责人"],
        "ui_regions": [
            {"name": "Fig.13a 预警响应配置", "description": "按 Blue/Yellow/Orange/Red warning 配置平台闪烁、微信、QQ、邮件等方式及接收人员。"},
            {"name": "Fig.13b 预警弹窗", "description": "红色弹窗显示预警时间、等级、地点和内容。"},
            {"name": "Fig.13c 预警信息记录", "description": "可按等级、区域、处置状态筛选；每行记录核查情况、处置状态、处置措施、检查人和原因分析。"},
        ],
        "actions": ["配置各等级通知策略", "查看预警弹窗", "按等级/区域/处置状态检索记录", "编辑或删除处置记录"],
        "datasets": [
            {"name": "预警响应策略", "description": "等级、通知方式、接收人员、联系方式。", "granularity": "预警等级 × 通知渠道", "fields": [
                {"name": "Warning level", "meaning": "Blue/Yellow/Orange/Red", "type": "enum"},
                {"name": "Alarm style", "meaning": "平台闪烁、微信、QQ、mail 等触达方式", "type": "string"},
                {"name": "Receiver / contact", "meaning": "接收人员及联系方式（截图已脱敏）", "type": "string"},
            ]},
            {"name": "预警事件", "description": "一次告警的时间、等级、位置与内容。", "granularity": "一次预警事件", "fields": [
                {"name": "Alert Time", "meaning": "预警产生时间", "type": "datetime"},
                {"name": "Alert Level", "meaning": "等级与风险含义", "type": "enum"},
                {"name": "Alert Location", "meaning": "坡面区域及台阶/标高", "type": "string"},
                {"name": "Alert Content", "meaning": "触发原因或超限指标", "type": "text"},
            ]},
            {"name": "预警处置记录", "description": "从触发到处置归档的台账。", "granularity": "预警事件", "fields": [
                {"name": "Alarm time / level / area", "meaning": "事件标识与等级、区域", "type": "mixed"},
                {"name": "Verify the situation", "meaning": "现场或人工核实情况", "type": "string"},
                {"name": "Processing status / measures", "meaning": "处置状态与措施", "type": "string"},
                {"name": "Inspectors / Cause analysis", "meaning": "检查人与原因分析", "type": "text"},
            ]},
        ],
        "extracted_records": [
            {
                "entity_type": "alert_event_example",
                "source_panel": "Fig.13b",
                "alert_time": "2024-04-25T15:13:56",
                "alert_level": "blue",
                "alert_level_text": "Blue Alert (Low Risk)",
                "location": "East Side of External Dump, +720",
                "content": "Cumulative displacement has exceeded the preset threshold",
            }
        ],
        "limitations": ["这是论文中的综合示意图，三幅子图拼在一张图中；文字较小处只抽取清晰可辨的字段。", "截图是作者部署系统的历史示例，不表示当前真实预警。"],
        "confidence": 0.91,
    },
    "fig08": {
        "screen_type": "device_management",
        "screen_title": "Equipment management services —— 设备管理",
        "function_summary": "这个页面按类型列出监测设备，并统计每类设备有多少台在线、多少台离线、多少台有提醒。它让管理员知道数据是从哪些设备来的、设备是否正常，也帮助 AI 理解：一条监测读数背后对应着哪类设备。",
        "primary_users": ["监测系统管理员", "设备运维人员"],
        "ui_regions": [
            {"name": "筛选与操作栏", "description": "按 Device type、Device name 检索；支持 New、review、Delete、Export。"},
            {"name": "设备统计表", "description": "每类设备一行：编号、类型、名称、在线数、离线数、告警数、设备图片和操作。"},
        ],
        "actions": ["按类型或名称筛选", "新增、修改、删除设备", "导出设备台账"],
        "datasets": [
            {"name": "设备台账与状态汇总", "description": "设备类型、设备名称、在线数量、离线数量、预警数量。", "granularity": "设备类型", "fields": [
                {"name": "id / Device type / Device name", "meaning": "设备台账分类信息", "type": "string"},
                {"name": "Online quantity / Offline quantity", "meaning": "在线与离线设备数量", "type": "integer"},
                {"name": "warning quantity", "meaning": "异常或预警设备数量", "type": "integer"},
            ]},
        ],
        "extracted_records": [
            {"entity_type": "equipment_overview", "visible_device_types": ["GNSS", "Crack gauge", "Blast vibrometer", "Bidirectional inclinometer", "Pore water pressure", "Multi-point displacement meter"], "gnss_status": {"online": 49, "offline": 0, "warning": 0}}
        ],
        "limitations": ["部分小字分辨率有限，只记录清晰可辨的设备类型与 GNSS 状态数量。", "设备台账反映的是论文示例时刻，不是实时在线状态。"],
        "confidence": 0.88,
    },
}


def get_evidence_meta() -> list[dict]:
    return copy.deepcopy(EVIDENCE)


def get_fixture(evidence_id: str) -> dict:
    if evidence_id not in ANALYSIS_FIXTURES:
        raise KeyError(f"离线回放没有登记该界面：{evidence_id}")
    return copy.deepcopy(ANALYSIS_FIXTURES[evidence_id])
