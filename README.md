# 边坡智析 Agent · 从空白项目开始的监测截图识图与对话工作台

> 2026-12-28 空白项目改版：**已移除 4 张预置论文截图、截图离线分析、截图抽取读数和 95 条教学仿真观测。** 项目启动后不包含任何预置业务数据。

## 1. 现在是什么

这是一个可以从**你上传的第一张监测软件截图**开始使用的本地 Web 项目：

- 默认首页是 **AI 助手对话页**，没有旧的教学演示快捷问题。
- 「看懂界面」只保留上传、拖拽、`Ctrl+V` 粘贴与识图历史，不再展示四张示例截图。
- 「查看数据」初始为空；只有你上传截图、核对草稿并确认后的读数才会出现在这里，来源标记为 **识图确认**。
- 「看趋势」「智能分析」已接入**人工确认的识图累计位移读数**：按测点聚合、按真实时间间隔计算速度、对照当前预警标准；同一测点只有一次读数时只做阈值对照并提示补数据，不会编造趋势速度。达到预警等级后可人工批准生成模拟工单并记录反馈；没有数据或未达等级时不会伪造结论或工单。
- 「处理与改进」没有预置工单、反馈或改进建议；只保留默认预警标准作为规则配置。
- 「清空全部数据」会删除所有业务数据并恢复空白项目，但保留本机模型配置与 API Key。

## 2. 核心功能

### 2.1 本机即时识图（默认 OCR 方式）

- 使用随项目放在 `local_packages/` 的 **RapidOCR 1.4.4 + ONNX Runtime CPU**，完全在本机识别。
- 支持 PNG / JPG / WebP / BMP，默认单张最大 8 MB。
- Pillow 校验、按 EXIF 纠正方向、RGB 化、最长边限制 2000px。
- OCR 返回文字、坐标、置信度后，由 Python 规则整理页面线索并抽取读数草稿。
- 支持累计位移、变化速度、裂缝宽度、降雨量；缺单位会标记「单位待核对」。
- 所有自动结果都是**待核对草稿**，人工修改/确认后才写入 `observations`；可丢弃并删除上传图片。

### 2.2 大模型接入（可选）

- 对话页右上角「模型设置」，支持 DeepSeek、通义千问 / 阿里云百炼、OpenAI、本机 Ollama、任意 OpenAI 兼容服务。
- API Key 只保存在本机 `data/chat_model.json`（已忽略、不进交付包），页面不回显；更换服务地址需要重新填写新服务密钥。
- 默认仍是本地规则回答；启用大模型后，一般问题由模型回答，数据/趋势/风险等仍先由本地确定性工具计算事实草稿再交给模型组织语言。模型输出标记「大模型 · 模型名」。
- 模型报错、超时或 401/403/404/429 等自动回退本地规则回答，并在界面显示「本地兜底」和原因。

### 2.3 大模型视觉 OCR（可选）

在模型设置的「图片识别方式（OCR）」中二选一：

| 方式 | 行为 | 隐私 |
|---|---|---|
| 本机 RapidOCR（默认） | RapidOCR 本机识字并抽取读数草稿 | 图片不出本机 |
| 大模型视觉识别 | 把原始截图按标准 OpenAI `image_url` 发送给所配置的视觉模型，由模型逐行转录并抽取读数 JSON | 远程模型会收到原始截图；本机模型只发给本机进程 |

- 需要模型支持图片输入，例如 DeepSeek `deepseek-flash`、通义 VL、`gpt-4o-mini` 或 Ollama 视觉模型；纯文字模型会失败并自动回退本机 OCR。
- 大模型返回的 JSON 必须经服务端规范化：只接受四类指标、校验有限数值、单位换算（cm→mm、m→mm、cm/天→mm/d）、时间解析、去重、置信度限制，缺少置信度按保守值显示。
- 页面会随模式显示「大模型视觉识别完成」「截图已发给所配置的模型服务」或「本机 OCR 兜底完成」及失败原因。
- 对话附件在视觉成功时标记「大模型视觉识图 · 模型名」，不再重复调用文字模型做第二次改写。

详见 [大模型视觉识图说明](docs/大模型视觉识图说明.md)。

## 3. 快速开始

环境：Windows x64 + Python 3.12 已在本机验证；本地 OCR 运行库随项目放在 `local_packages/`（约 274 MB），无需联网安装。

```powershell
cd slope_agent

# 启动 Web 工作台（默认 http://127.0.0.1:8765）
python run.py web --open

# 清空全部业务数据、恢复空白项目（不删除模型配置）
python run.py reset
```

> 旧版的 `run.py demo` 预置演示命令已移除；测试中若需旧版规则/趋势回归夹具，只在 `tests/support.py` 显式生成临时占位数据，不会写回产品数据目录。

## 4. 数据与重置边界

- 空白库只保留 schema 和一条默认预警标准规则配置（`rule_versions` 中 v1，用于阈值初筛/规则引擎，属于配置参数，不是业务数据）。
- 初始表：`evidence=0`、`observations=0`、`points=0`、`agent_runs=0`、`live_analyses=0`、`chat_conversations=0`、`work_orders=0`、`feedback=0`、`rule_proposals=0`。
- 原文件 `data/evidence/paper_fig08_device_management.jpg`、`paper_fig09_data_management.jpg`、`paper_fig12_visualization.jpg`、`paper_fig13_alert_management.jpg` 已删除。
- 上传新截图：`data/uploads/` 保存规范化 PNG；`live_analyses` 保存 OCR/视觉结果与待核对草稿；确认后写 `local_records` 与 `observations`（`source_kind=local_image_ocr`、`quality_flag=ocr_confirmed`）。
- 趋势/风险分析的正式输入是 `source_kind=local_image_ocr` 且 `metric=cumulative_displacement_mm` 的人工确认读数（旧教学序列仅在显式测试夹具中存在）。同一测点至少两次不同时间读数才能计算 delta、日均速度和回归斜率；单次只做累计位移阈值对照。验证工单链路需要确认读数达到当前标准的预警线；当前实际确认样本均较小，因此分析结果为 monitoring、没有工单属于正确结果。误报反馈会记录并关闭工单，但本地数据没有固定回放基准集，不会自动生成虚假的规则优化提案。
- 删除四张预置图后，旧版 `app/perception.py` 的离线标注回放只在测试专用夹具中存在，不会由产品启动或 `reset` 调用；`app/catalog.py` 保留为历史证据元数据/离线分析资料，不在运行时作为预置内容展示。

## 5. 主要目录

```text
slope_agent/
├─ run.py                         web / reset CLI（demo 已移除）
├─ app/
│  ├─ server.py                   HTTP API；空项目读取、上传、模型配置
│  ├─ seed.py                     reset_demo：仅清空并建立空白库 + 默认规则
│  ├─ store.py                    seed_baseline_rule；旧夹具 seed_demo_reference_data 仅测试用
│  ├─ local_vision.py             本机 RapidOCR + 规则抽取
│  ├─ llm_vision.py               大模型视觉识图请求、严格 JSON 规范化
│  ├─ local_service.py            图片校验/保存/确认/入库/规则初筛
│  ├─ model_config.py             模型配置、密钥本机保存与脱敏、vision_engine
│  ├─ llm.py                      OpenAI 兼容客户端、文字回答与视觉识图共用
│  ├─ chat.py                     对话意图、无数据诚实回答、附件识图联动
│  ├─ db.py / domain.py / rules.py / analytics.py / agent.py / optimizer.py
│  └─ catalog.py / perception.py  历史论文证据元数据与离线标注（旧夹具用）
├─ static/                        对话首页 + 工作台（已适配空白状态）
├─ tests/
│  ├─ support.py                  测试专用临时占位图/旧演示夹具，不在产品目录保留
│  ├─ test_empty_project.py       新增：空白启动、无数据不造结论、上传首条真实数据
│  ├─ test_local_vision.py        本机 OCR、确认入库、规则提示、失败回滚
│  ├─ test_chat.py                对话意图、风险/趋势/数据回答
│  ├─ test_llm_chat.py            模型设置/密钥脱敏/文字大模型/回退
│  ├─ test_llm_vision.py          视觉 OCR 请求/解析/回退/无图泄密
│  └─ test_core.py                旧规则/工单/反馈/接口回归（显式夹具）
├─ local_packages/                离线 OCR 运行库（约274MB）
├─ data/
│  ├─ demo.db                    当前空项目数据库（图表、对话、识图待核对记录均由你产生）
│  ├─ uploads/                   你的上传图片
│  ├─ chat_model.json            本机模型设置与API Key（已忽略，不进交付包）
│  └─ evidence/                  已删除，不再存在
└─ docs/
   ├─ 本地即时识图说明.md
   ├─ 大模型接入说明.md
   ├─ 大模型视觉识图说明.md
   ├─ 对话首页说明.md
   ├─ 任务进度总结图（工作区根目录）
   ├─ test_results.txt           当前自动化测试实际输出
   ├─ ui_empty_project_check.txt 空白状态前端检查输出
   └─ screenshots/               历史界面截图；旧演示截图不代表当前初始数据
```

## 6. 验证结果

- **52 / 52 自动化测试通过**（含 3 项空白项目测试、3 项确认识图读数全链路测试 + 46 项旧/模型/OCR 回归）：
  - 全新数据库无 evidence / observations / points / runs / work orders / proposals / local analyses / conversations；只保留 1 条默认规则。
  - `/api/evidence` 返回空；`/api/demo/config` 无预置 points/dates/zones；`/api/observations` total=0。
  - `/api/analytics` 返回 `empty=true`；`POST /api/runs` 400 不生成风险记录；对话问趋势/风险/数据分别返回 `trend_no_data` / `risk_no_data` / 空白数据说明，不调用大模型，不伪造曲线或结论。
  - 从空白开始上传一张新截图 → 2 条待核对草稿 → 人工确认 → 观测仅这 2 条、screenshot=0、simulation=0、evidence=0；再 reset 回到 0。
  - **新增确认识图读数闭环**：单次累计位移 15mm 可运行风险分析但不编造速度（monitoring）；两次确认 36.8→42mm（相隔1天）自动得到 delta=+5.2mm、日均+5.2mm/天、按规则累计达橙色线→risk_run source_kind=local_image_ocr、status=awaiting_approval→人工批准生成橙色模拟工单→误报反馈关闭工单且不生成不实的自动优化提案；对话问趋势/风险也直接引用 PIPE-01 已确认读数并给出橙色结论。
  - 所有旧规则/工单/反馈/视觉识图/模型回退测试仍通过；旧测试夹具在 `tests/support.py` 生成临时占位 JPEG，不使用原论文截图。
- **空白项目前端 jsdom 检查 `docs/ui_empty_project_check.txt`：8 组通过、0 运行时错误**：
  1. 默认 AI 助手只给上传/帮助/数据/能力快捷入口，不再出现旧趋势风险示例；
  2. 首页显示 0 预置截图、0 预置观测、三步开始使用，无旧统计与证据卡；
  3. 看懂界面只有上传与历史，不出现 Fig.9/12/13/8 或四张示例；
  4. 数据页空状态，无教学演示/Fig.9/110 字样；
  5. 趋势页空状态，无 GNSS 曲线或 49.0 等演示值；
  6. 智能分析无三个预置场景、无运行按钮、无东帮/北帮预置区域；
  7. 处理与改进无预置工单/建议，只保留默认基准规则，不教用户去选已不存在的演示场景；
  8. `data/evidence` 目录不存在，dashboard 全部业务计数为 0，用户 DeepSeek 配置仍在。
- Edge 已打开的项目标签在修改前处于最小化状态，本次未强行 restore；以正在运行的 `http://127.0.0.1:8765` 页面为准（刷新即可看到空状态）。

## 7. 已知边界

- 这是课程原型，默认预警阈值是教学参数，不是矿山正式规定，不能用于真实生产指挥。
- 本机 OCR 对模糊/低清/复杂英文小字可能误识；大模型视觉也可能看错，所有草稿必须人工核对。
- 启用大模型视觉后原始截图会发给所配置模型服务，请勿上传敏感或未授权内容；API Key 仅本机配置。
- 空白项目没有预置业务内容；现在趋势/风险/工单流程直接使用人工确认的累计位移读数。只有同测点两次或以上不同时间读数才有变化量和速度；单次只做阈值对照，没有数据时页面和 API 会诚实返回空/无数据。
- 当前确认识图数据驱动的趋势只针对 `cumulative_displacement_mm`；同一次上传的多测点只是不同测点的并列单次读数，不互相计算差值。确认时用户应确保同一测点编号、测量时间准确，至少两个不同时间点才有速度/趋势；识别错误的旧读数请先在数据页清理。默认 v1 阈值为固定教学参数，读数很低时不会触发工单。
