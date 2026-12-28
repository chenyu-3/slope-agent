/* 边坡智析 Agent · 无外部前端依赖的原型工作台 */
(() => {
  "use strict";

  const S = {
    page: "chat",
    dashboard: null,
    evidence: [],
    config: null,
    selectedEvidence: "fig09",
    busy: null,
    analytics: null,
    analyticsPoint: "GNSS-01",
    analyticsDate: null,
    visited: new Set(["chat"]),
    obs: null,
    obsSource: "",
    obsQuery: "",
    scenario: "multi",
    decisionForm: { as_of: null, zone: "东帮示范坡面" },
    currentRun: null,
    feedback: { outcome: "confirmed", cause: "", comment: "" },
    work: { proposals: [], orders: [], rules: null },
    highlightProposal: null,
    justProposed: null,
    toastTimer: null,
    localAnalysis: null,
    localDrafts: [],
    localHistory: [],
    localBusy: false,
    localError: "",
    chatConversationId: null,
    chatMessages: [],
    chatConversations: [],
    chatDraft: "",
    chatAttachment: null,
    chatBusy: false,
    chatBusyAttachment: false,
    chatError: "",
    chatLoadingConversation: false,
    modelStatus: null,
    modelSettingsOpen: false,
    modelForm: null,
    modelSaving: false,
    modelTest: null,
  };

  const PAGE_META = {
    chat: ["AI 助手", "边坡智析 AI 助手"],
    overview: ["项目首页", "边坡监测智能分析演示"],
    interfaces: ["体验步骤 1 / 5", "看懂监测软件界面"],
    data: ["体验步骤 2 / 5", "查看整理好的数据"],
    trend: ["体验步骤 3 / 5", "看看位移怎么变化"],
    decision: ["体验步骤 4 / 5", "让 AI 分析一次险情"],
    work: ["体验步骤 5 / 5", "处理反馈与改进预警"],
  };

  const LEVEL_COLORS = { blue: "#3b82f6", yellow: "#eab308", orange: "#f97316", red: "#ef4444", none: "#64748b" };
  const LEVEL_LABELS = { none: "未到预警线", blue: "蓝色提醒", yellow: "黄色提醒", orange: "橙色提醒", red: "红色提醒" };
  const OUTCOME_LABEL = {
    confirmed: "提醒得对",
    false_positive: "误报了",
    sensor_fault: "设备有问题",
    duplicate: "重复提醒",
  };
  const RUN_STATUS = {
    done: "已完成",
    awaiting_approval: "等你确认是否处理",
    awaiting_feedback: "等你反馈处理结果",
    data_quality_review: "先检查设备，再决定",
    monitoring: "继续观察",
    feedback_recorded: "反馈已收到",
    executing: "执行中",
  };
  const METRIC_LABEL = {
    raw_monitor_x: "X 方向读数",
    raw_monitor_y: "Y 方向读数",
    raw_monitor_z: "Z 方向读数",
    cumulative_displacement_mm: "累计位移",
    displacement_rate_mm_per_day: "变化速度",
    crack_width_mm: "裂缝宽度",
    rainfall_mm: "降雨量",
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }
  function fmtTime(iso, withTime = true) {
    if (!iso) return "—";
    const s = String(iso);
    return withTime ? s.slice(0, 16).replace("T", " ") : s.slice(0, 10);
  }
  function fmtDate(iso) { return String(iso || "").slice(5, 10); }
  function num(value, digits = 2) {
    if (value === null || value === undefined || value === "") return "—";
    const n = Number(value);
    if (Number.isNaN(n)) return esc(value);
    return Number.isInteger(n) ? n.toFixed(digits === 2 ? 1 : digits) : n.toFixed(digits);
  }
  function percent(value) { return `${Math.round(Number(value) * 100)}%`; }
  function levelMeta(level) {
    return (S.config?.levels || {})[level] || { label: level, short: level, color: "#64748b" };
  }
  function levelPill(level, text) {
    return `<span class="pill ${esc(level)}">${esc(text || levelMeta(level).label)}</span>`;
  }
  function statusPill(status) {
    const cls = status === "awaiting_approval" || status === "awaiting_feedback" ? "orange" :
      status === "data_quality_review" ? "yellow" :
      status === "monitoring" ? "gray" :
      status === "feedback_recorded" || status === "done" ? "teal" : "gray";
    return `<span class="pill ${cls}">${esc(RUN_STATUS[status] || status)}</span>`;
  }
  function analysisModeLabel(mode) {
    if (mode === "huawei_maas") return "华为云 AI 在线分析";
    if (mode === "offline_replay_fallback") return "备用演示结果（云端暂不可用）";
    return "已人工核对的演示结果";
  }
  function analysisModePill(mode) {
    const cls = mode === "huawei_maas" ? "green" : mode === "offline_replay_fallback" ? "orange" : "gray";
    return `<span class="pill ${cls}">${esc(analysisModeLabel(mode))}</span>`;
  }
  function toast(message, type = "info") {
    const wrap = $("#toast-wrap");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    wrap.appendChild(el);
    window.setTimeout(() => { el.style.opacity = "0"; el.style.transform = "translateY(6px)"; el.style.transition = ".25s"; }, 3600);
    window.setTimeout(() => el.remove(), 3900);
  }

  async function api(path, options = {}) {
    const opts = { method: options.method || "GET", headers: { "Content-Type": "application/json" } };
    if (opts.method !== "GET") opts.body = JSON.stringify(options.body || {});
    let response;
    try { response = await fetch(path, opts); }
    catch (err) { throw new Error("连接不上演示服务，请确认项目仍在运行，然后刷新页面。"); }
    let data = null;
    try { data = await response.json(); } catch (_) { data = null; }
    if (!response.ok) throw new Error((data && (data.error || data.detail)) || `请求失败（HTTP ${response.status}）`);
    return data;
  }

  function updateHeader() {
    if (!S.dashboard) return;
    const meta = PAGE_META[S.page];
    $("#page-eyebrow").textContent = meta[0];
    $("#page-title").textContent = meta[1];
    $$(".sidebar .nav button").forEach(b => b.classList.toggle("active", b.dataset.page === S.page));
    const provider = S.dashboard.provider;
    const badge = $("#mode-badge");
    badge.textContent = provider.id === "offline" ? "本地运行" : (provider.configured ? "华为云 AI 模式" : "华为云未配置 · 本地运行");
    badge.title = provider.detail;
    badge.classList.toggle("cloud", provider.id === "huawei_maas" && provider.configured);
    $("#rule-badge").textContent = `预警标准 ${S.dashboard.active_rule.version}`;
  }

  async function refreshCore() {
    const [dashboard, config] = await Promise.all([api("/api/dashboard"), api("/api/demo/config")]);
    S.dashboard = dashboard;
    S.evidence = S.dashboard.evidence;
    S.config = config;
    if (S.page === "decision" && !S.currentRun && (config?.points || []).length) {
      S.decisionForm = { as_of: config.final_as_of, zone: config.zones[0] || "" };
    }
    updateHeader();
  }

  /* ============================================================
   * Boot / navigation
   * ============================================================ */
  async function boot() {
    $("#main").innerHTML = `<div class="loading-panel"><div class="spinner"></div><span>正在准备好页面…</span></div>`;
    try {
      const [dashboard, config, chatHistory, modelStatus] = await Promise.all([api("/api/dashboard"), api("/api/demo/config"), api("/api/chat/conversations"), api("/api/chat/model/status")]);
      S.dashboard = dashboard;
      S.evidence = dashboard.evidence;
      S.config = config;
      S.chatConversations = chatHistory.items || [];
      S.modelStatus = modelStatus.status || null;
      S.analyticsDate = config.final_as_of;
      S.decisionForm = { as_of: config.final_as_of, zone: config.zones[0] };
      S.selectedEvidence = S.evidence.some(e => e.id === S.selectedEvidence) ? S.selectedEvidence : (S.evidence[0]?.id || "");
      updateHeader();
      render();
    } catch (err) {
      $("#main").innerHTML = `<div class="panel panel-pad"><div class="notice danger"><b>初始化失败：</b>${esc(err.message)}</div></div>`;
    }
  }

  async function navigate(page) {
    if (!PAGE_META[page]) return;
    S.page = page;
    S.visited.add(page);
    try {
      if (page === "interfaces") await loadLocalHistory();
      if (page === "data") await loadObservations();
      if (page === "trend") await loadAnalytics();
      if (page === "work") await loadWork();
    } catch (err) { toast(err.message, "error"); }
    render();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function render() {
    updateHeader();
    document.body.classList.toggle("chat-mode", S.page === "chat");
    const renderers = { chat: renderChat, overview: renderOverview, interfaces: renderInterfaces, data: renderData, trend: renderTrend, decision: renderDecision, work: renderWork };
    const main = $("#main");
    main.innerHTML = renderers[S.page]();
    main.firstElementChild?.classList.add("fade-in");
    renderChatHistorySide();
    if (S.page === "chat") {
      window.requestAnimationFrame(() => {
        const box = $("#chat-scroll");
        if (box) box.scrollTop = box.scrollHeight;
        if (!S.chatBusy && !S.chatLoadingConversation) $("#chat-input")?.focus({ preventScroll: true });
        const ta = $("#chat-input");
        if (ta) { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 168) + "px"; }
      });
    }
  }

  /* ============================================================
   * AI 对话首页
   * ============================================================ */
  function renderChatHistorySide() {
    const wrap = $("#chat-history-side");
    if (!wrap) return;
    if (!S.chatConversations.length) {
      wrap.innerHTML = `<div class="chat-history-empty">还没有历史对话</div>`;
      return;
    }
    wrap.innerHTML = S.chatConversations.slice(0, 8).map(c => `<button class="chat-history-entry ${c.id === S.chatConversationId ? "active" : ""}" data-action="chat-open" data-id="${c.id}" title="${esc(c.title)}"><span class="chat-history-glyph">◌</span><span>${esc(c.title)}</span></button>`).join("");
  }

  function _mdInline(text) {
    return text
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  }

  function renderChatMarkdown(source) {
    const escaped = esc(source || "");
    const lines = escaped.split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const raw = lines[i];
      const line = raw.trim();
      if (!line) { i++; continue; }
      // Markdown 表格
      if (line.startsWith("|") && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1]) && lines[i + 1].includes("-")) {
        const cells = s => s.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(x => _mdInline(x.trim()));
        const headers = cells(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith("|")) { rows.push(cells(lines[i].trim())); i++; }
        out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${headers.map(h => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr>${r.map((c, idx) => `<td${idx > 0 ? ' style="text-align:right"' : ""}>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
        continue;
      }
      // 无序列表
      if (/^[-•]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-•]\s+/.test(lines[i])) { items.push(`<li>${_mdInline(lines[i].trim().replace(/^[-•]\s+/, ""))}</li>`); i++; }
        out.push(`<ul class="md-list">${items.join("")}</ul>`);
        continue;
      }
      // 有序列表
      if (/^\d+\.\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) { items.push(`<li>${_mdInline(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`); i++; }
        out.push(`<ol class="md-list md-ol">${items.join("")}</ol>`);
        continue;
      }
      out.push(`<p>${_mdInline(line)}</p>`);
      i++;
    }
    return out.join("");
  }

  function renderChatMessage(m) {
    const meta = m.meta || {};
    if (m.role === "user") {
      const att = meta.attachment;
      const pic = att && (att.preview_url || att.image_url);
      return `<div class="chat-row user">
        <div class="chat-user-wrap">
          <div class="chat-bubble user">${pic ? `<div class="chat-user-attachment"><img src="${esc(pic)}" alt="上传的截图"><span>${esc(att.filename || "截图")}</span></div>` : ""}${m.content ? `<div class="chat-user-text">${esc(m.content)}</div>` : ""}</div>
        </div>
      </div>`;
    }
    const action = meta.action;
    const actionHtml = action ? `<button class="chat-action-btn" data-action="chat-action" data-type="${esc(action.type)}" data-page="${esc(action.page || "")}" data-id="${esc(action.id || "")}">${esc(action.label)}</button>` : "";
    const suggestions = Array.isArray(meta.suggestions) && meta.suggestions.length ? `<div class="chat-followups"><span>你也可以接着问</span>${meta.suggestions.map(s => `<button data-action="chat-suggest" data-text="${esc(s)}">${esc(s)}</button>`).join("")}</div>` : "";
    const engineTag = meta.engine === "llm_vision"
      ? `<span class="chat-local-tag llm">大模型视觉识图${meta.model ? ` · ${esc(meta.model)}` : ""}</span>`
      : meta.engine === "llm" ? `<span class="chat-local-tag llm">大模型${meta.model ? ` · ${esc(meta.model)}` : ""}</span>`
      : meta.engine === "local_fallback" ? `<span class="chat-local-tag fallback">本地兜底</span>` : `<span class="chat-local-tag">本地规则</span>`;
    const visionFallbackNote = meta.analysis_engine === "local_fallback" ? `<div class="chat-fallback-note"><b>大模型视觉识图没有成功，已自动用本机 OCR 兜底。</b>${meta.analysis_fallback_reason ? `<span>${esc(meta.analysis_fallback_reason)}</span>` : ""}<small>下面的读数来自本机 RapidOCR，请对照原图仔细核对；可换用支持图片输入的视觉模型。</small></div>` : "";
    const replyFallbackNote = meta.engine === "local_fallback" ? `<div class="chat-fallback-note"><b>大模型这次没有回答成功，已自动改用本地规则回答。</b>${meta.fallback_reason ? `<span>${esc(meta.fallback_reason)}</span>` : ""}<small>可以点右上角「模型设置」检查配置后重试。</small></div>` : "";
    const fallbackNote = visionFallbackNote + replyFallbackNote;
    return `<div class="chat-row assistant">
      <div class="chat-assistant-avatar" aria-hidden="true"><svg viewBox="0 0 48 48"><path d="M5 37 19 13l8 14 5-8 11 18H5Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/><circle cx="36" cy="12" r="4" fill="currentColor"/></svg></div>
      <div class="chat-assistant-main">
        <div class="chat-author">边坡智析 AI 助手 ${engineTag}</div>
        <div class="chat-bubble assistant md-content">${renderChatMarkdown(m.content || "")}</div>
        ${fallbackNote}
        ${actionHtml}${suggestions}
      </div>
    </div>`;
  }

  function renderChatWelcome() {
    const hasSim = (S.dashboard?.stats?.simulated_observations || 0) > 0;
    const vision = Boolean(S.modelStatus?.active && S.modelStatus?.vision_active);
    const starters = hasSim ? [
      { action: "chat-pick-file", tone: "teal", icon: "图", title: "识别一张新截图", desc: "上传、拖拽或 Ctrl+V 粘贴，几秒读图" },
      { action: "chat-suggest", text: "今天的数据有什么变化？", tone: "blue", icon: "势", title: "今天的数据有什么变化？", desc: "看累计位移、变化速度和区域对比" },
      { action: "chat-suggest", text: "帮我分析一下现在有没有风险", tone: "orange", icon: "险", title: "现在有没有风险？", desc: "按预警标准分析东帮坡面并给出建议" },
      { action: "chat-suggest", text: "你能做什么？", tone: "purple", icon: "问", title: "你能做什么？", desc: "了解助手能力和使用方式" },
    ] : [
      { action: "chat-pick-file", tone: "teal", icon: "图", title: "识别一张新截图", desc: vision ? "发送后用已接入的大模型视觉识图" : "上传、拖拽或 Ctrl+V，用本机 OCR 识图" },
      { action: "chat-suggest", text: "怎么上传截图？", tone: "blue", icon: "传", title: "怎么上传并保存？", desc: "了解上传、核对草稿和确认入库的步骤" },
      { action: "chat-suggest", text: "现在有多少条数据？", tone: "orange", icon: "数", title: "看看我的数据", desc: "查看已确认读数和识图记录，不含预置数据" },
      { action: "chat-suggest", text: "你能做什么？", tone: "purple", icon: "问", title: "你能做什么？", desc: "了解助手在当前空白项目里能做什么" },
    ];
    const intro = vision
      ? "可以上传一张新的监测软件截图，由已接入的大模型视觉模型识别；也可以问我数据、帮助或预警标准。"
      : "可以上传一张新的监测软件截图，用本机 OCR 识别；也可以问我数据、帮助或预警标准。";
    return `<div class="chat-welcome">
      <div class="chat-welcome-mark"><svg viewBox="0 0 48 48"><path d="M5 37 19 13l8 14 5-8 11 18H5Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/><circle cx="36" cy="12" r="4" fill="currentColor"/></svg></div>
      <h1>有什么可以帮你？</h1>
      <p>我是边坡智析 AI 助手。${esc(intro)}</p>
      <div class="chat-starters">${starters.map(s => `<button class="chat-starter ${s.tone}" data-action="${s.action}" ${s.text ? `data-text="${esc(s.text)}"` : ""}><span class="starter-ico">${s.icon}</span><span><b>${esc(s.title)}</b><small>${esc(s.desc)}</small></span></button>`).join("")}</div>
    </div>`;
  }

  const MODEL_PRESETS = {
    deepseek: { label: "DeepSeek", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
    qwen: { label: "通义千问 / 阿里云百炼", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus" },
    qwen_vl: { label: "通义千问 VL（视觉识图）", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-vl-plus" },
    openai: { label: "OpenAI", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
    ollama: { label: "本机 Ollama（免密钥）", base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5:7b" },
    ollama_vision: { label: "本机 Ollama · 视觉模型", base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5vl:7b" },
    custom: { label: "其他 OpenAI 兼容服务（自定义）", base_url: "", model: "" },
  };

  function modelPresetFor(url, model = "") {
    const value = String(url || "").replace(/\/+$/, "").toLowerCase();
    const wantedModel = String(model || "").trim().toLowerCase();
    for (const [key, p] of Object.entries(MODEL_PRESETS)) {
      if (key !== "custom" && p.base_url && value === p.base_url.toLowerCase() && wantedModel && p.model.toLowerCase() === wantedModel) return key;
    }
    for (const [key, p] of Object.entries(MODEL_PRESETS)) {
      if (key !== "custom" && p.base_url && value === p.base_url.toLowerCase()) return key;
    }
    return "custom";
  }

  function modelFormFromStatus(status) {
    const s = status || {};
    return {
      base_url: s.base_url || "", model: s.model || "", api_key: "",
      timeout: s.timeout || 75, temperature: s.temperature !== undefined ? s.temperature : 0.4,
      enabled: s.configured ? Boolean(s.enabled) : true,
      vision_engine: s.vision_engine === "llm" ? "llm" : "local",
    };
  }

  function openModelSettings() {
    if (S.chatBusy) { toast("请等这条消息回答完，再调整模型设置。", "info"); return; }
    S.modelForm = modelFormFromStatus(S.modelStatus);
    S.modelTest = null;
    S.modelSettingsOpen = true;
    render();
  }

  function closeModelSettings() {
    if (S.modelSaving) return;
    S.modelSettingsOpen = false;
    S.modelForm = null;
    S.modelTest = null;
    render();
  }

  function renderModelSettings() {
    const s = S.modelStatus || {};
    const f = S.modelForm || modelFormFromStatus(s);
    const preset = modelPresetFor(f.base_url, f.model);
    const savedPreset = modelPresetFor(s.base_url, s.model);
    const visionLlm = f.vision_engine === "llm";
    const options = Object.entries(MODEL_PRESETS).map(([key, p]) => `<option value="${key}" ${key === preset ? "selected" : ""}>${esc(p.label)}</option>`).join("");
    const keyPlaceholder = s.has_api_key && !String(savedPreset).startsWith("ollama") ? "已保存在本机，留空表示不修改" : (String(preset).startsWith("ollama") ? "本机 Ollama 可不填" : "粘贴 API Key，例如 sk-…");
    const statusPill = s.active ? `<span class="pill green lg">${s.vision_active ? "大模型已启用 · 视觉识图" : "大模型已启用"}</span>` : s.configured ? `<span class="pill orange lg">已配置 · 未启用</span>` : `<span class="pill gray lg">尚未配置</span>`;
    const privacyHtml = visionLlm
      ? `当前选择的是<b>大模型视觉识别</b>：保存并启用后，你上传的<b>原始截图会发送给所配置的模型服务商</b>，由模型读取图片、转录文字并抽取读数；你的问题、最近对话和工具结果也会发送给该模型用于组织回答。模型必须支持图片输入，调用可能产生额外费用。若大模型识图失败，会自动改用本机 RapidOCR 并明确提示。`
      : `当前选择的是<b>本机 OCR</b>：原始截图只在本机用 RapidOCR 处理，<b>不会把图片发给模型</b>。若同时启用大模型回答，你的问题、最近对话历史和本机 OCR 出的文字会发送给所配置的模型服务商用于生成回答。`;
    const testHtml = S.modelTest ? `<div class="model-test ${S.modelTest.ok ? "ok" : "error"}"><b>${S.modelTest.ok ? "✓ " : "✕ "}${esc(S.modelTest.message)}</b>${S.modelTest.ok ? "" : `<span>配置已保存在本机；在连接成功前，对话会自动回退到本地规则回答。</span>`}</div>` : "";
    return `<div class="model-backdrop">
      <section class="model-modal" role="dialog" aria-modal="true" aria-labelledby="model-modal-title">
        <div class="model-modal-head">
          <div class="model-modal-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="4"/><path d="M9 9h6v6H9zM9 2v2M15 2v2M9 20v2M15 20v2M2 9h2M2 15h2M20 9h2M20 15h2"/></svg></div>
          <div class="model-modal-headcopy"><h2 id="model-modal-title">接入大模型</h2><p>${esc(s.detail || "填写任意 OpenAI 兼容服务的地址、模型和 API Key。")}</p></div>
          <div class="model-modal-headside">${statusPill}</div>
        </div>
        ${testHtml}
        <form id="model-settings-form" class="model-form" autocomplete="off">
          <div class="form-field"><label for="model-preset">服务商</label><select id="model-preset" data-model-field="preset">${options}</select><div class="field-help">支持 DeepSeek、通义千问（百炼）、OpenAI，以及 Ollama 等任何 OpenAI 兼容的 <code>/chat/completions</code> 服务。</div></div>
          <div class="form-field"><label for="model-base-url">服务地址 Base URL</label><input id="model-base-url" type="url" spellcheck="false" placeholder="https://api.deepseek.com/v1" value="${esc(f.base_url)}" data-model-field="base_url"><div class="field-help">填到 <code>/v1</code> 这一层即可；不要填密钥或完整的聊天路径。</div></div>
          <div class="form-field"><label for="model-name">模型名称</label><input id="model-name" type="text" spellcheck="false" placeholder="例如 deepseek-chat、qwen-plus、gpt-4o-mini" value="${esc(f.model)}" data-model-field="model" maxlength="160"><div class="field-help">必须填服务商控制台里实际可用的模型 ID。本机 Ollama 填已经 <code>ollama pull</code> 的模型名。</div></div>
          <div class="form-field"><label for="model-api-key">API Key <span class="field-secret">仅保存在本机</span></label><input id="model-api-key" type="password" autocomplete="new-password" spellcheck="false" placeholder="${esc(keyPlaceholder)}" value="${esc(f.api_key || "")}" data-model-field="api_key"><div class="field-help">密钥只写入本机 <code>data/chat_model.json</code>，不会在页面回显、不会写进对话记录或交付包。更换服务地址后需要重新填写该服务的密钥。</div></div>
          <div class="form-grid model-params">
            <div class="form-field"><label for="model-timeout">等待回复超时（秒）</label><input id="model-timeout" type="number" min="5" max="300" step="1" value="${esc(f.timeout)}" data-model-field="timeout"></div>
            <div class="form-field"><label for="model-temperature">回答温度（0–1.5）</label><input id="model-temperature" type="number" min="0" max="1.5" step="0.1" value="${esc(f.temperature)}" data-model-field="temperature"><div class="field-help">越低越严谨稳定，建议 0.3–0.5。</div></div>
          </div>
          <div class="vision-mode-box">
            <div class="vision-mode-title"><b>图片识别方式（OCR）</b><small>只影响上传截图的文字与读数识别，不影响纯文字问答</small></div>
            <label class="vision-option ${!visionLlm ? "selected" : ""}"><input type="radio" name="model-vision-engine" value="local" ${!visionLlm ? "checked" : ""} data-model-field="vision_engine"><span><b>本机 RapidOCR <em>默认</em></b><small>不联网、不额外收费，图片不出本机；速度快但复杂或低清截图识别较弱。</small></span></label>
            <label class="vision-option ${visionLlm ? "selected llm" : ""}"><input type="radio" name="model-vision-engine" value="llm" ${visionLlm ? "checked" : ""} data-model-field="vision_engine"><span><b>大模型视觉识别 <em>需要视觉模型</em></b><small>把原始截图交给上面配置的模型，由它转录全部文字并抽取读数；通常更能处理复杂排版，但更慢、按模型计费，且图片会发给模型服务。</small></span></label>
            ${visionLlm ? `<div class="vision-hint">请确认当前模型支持图片输入，例如通义千问 VL、gpt-4o-mini、Ollama 的视觉模型；纯文字模型（例如部分 deepseek-chat 配置）收到图片会报错，届时自动回退本机 OCR。</div>` : ""}
          </div>
          <label class="model-enable"><input id="model-enabled" type="checkbox" ${f.enabled ? "checked" : ""} data-model-field="enabled"><span><b>启用大模型回答</b><small>关闭后保留配置，对话回答和图片识别都使用本地规则 / 本机 OCR。</small></span></label>
          <div class="model-privacy-note"><b>数据会发到哪里？</b><p>${privacyHtml}</p></div>
          <div class="model-modal-actions">
            <button class="btn primary" type="submit" ${S.modelSaving ? "disabled" : ""}>${S.modelSaving ? `<span class="spinner"></span> 正在保存并测试连接…` : "保存并测试连接"}</button>
            <button class="btn ghost" type="button" data-action="model-close" ${S.modelSaving ? "disabled" : ""}>暂不修改</button>
            ${s.source === "local_settings" ? `<button class="model-clear-btn" type="button" data-action="model-clear" ${S.modelSaving ? "disabled" : ""}>删除本机保存的配置</button>` : ""}
          </div>
          <div class="model-modal-foot">保存后会发送一条很短的“连接成功”测试请求。若模型暂时连不上，聊天仍可使用本地规则回答，不会中断。</div>
        </form>
      </section>
    </div>`;
  }

  async function saveModelSettings() {
    if (S.modelSaving || !S.modelForm) return;
    const f = S.modelForm;
    S.modelSaving = true;
    S.modelTest = null;
    render();
    let savedOk = false;
    try {
      const payload = { base_url: f.base_url, model: f.model, api_key: f.api_key || "", timeout: f.timeout, temperature: f.temperature, enabled: Boolean(f.enabled), vision_engine: f.vision_engine || "local" };
      const saved = await api("/api/chat/model/save", { method: "POST", body: payload });
      savedOk = true;
      S.modelStatus = saved.status;
      if (f.api_key) f.api_key = "";
      if (!saved.status.enabled || !saved.status.configured) {
        S.modelTest = { ok: true, message: "配置已保存在本机。大模型当前未启用，回答仍由本地规则生成。" };
      } else {
        const test = await api("/api/chat/model/test", { method: "POST", body: {} });
        S.modelStatus = test.status || S.modelStatus;
        S.modelTest = test.ok ? { ok: true, message: `连接成功 · ${S.modelStatus.provider_label} / ${S.modelStatus.model} · 延迟 ${test.latency_ms} ms · 图片识别：${S.modelStatus.vision_active ? "大模型视觉（需模型支持图片输入）" : "本机 OCR"}` } : { ok: false, message: test.error || "连接测试没有通过。" };
        toast(test.ok ? (S.modelStatus.vision_active ? "大模型已连接，上传截图将由大模型视觉识别。" : "大模型已连接，现在开始由它组织文字回答。") : "配置已保存，但连接测试未通过。", test.ok ? "success" : "error");
      }
    } catch (err) {
      S.modelTest = { ok: false, message: err.message };
      toast(err.message, "error");
    } finally {
      if (!savedOk && S.modelForm) { /* 保留用户填写内容，修改后可重试 */ }
      S.modelSaving = false;
      render();
    }
  }

  async function clearSavedModelSettings() {
    if (S.modelSaving) return;
    if (!window.confirm("删除本机保存的大模型地址、模型名和 API Key？环境变量里的配置不受影响，删除后可用本地规则继续聊天。")) return;
    try {
      const res = await api("/api/chat/model/clear", { method: "POST", body: {} });
      S.modelStatus = res.status;
      S.modelForm = modelFormFromStatus(res.status);
      S.modelTest = { ok: true, message: "已删除页面保存在本机的模型配置。" };
      toast("已删除本机保存的模型配置。", "success");
      render();
    } catch (err) { S.modelTest = { ok: false, message: err.message }; render(); }
  }

  function renderChat() {
    const msgs = S.chatMessages || [];
    const hasConversation = msgs.length > 0 || S.chatConversationId;
    const mst = S.modelStatus || {};
    const visionOn = Boolean(mst.active && mst.vision_active);
    const busyText = S.chatBusyAttachment ? (visionOn ? `正在调用 ${mst.model || "大模型"} 视觉识别截图，请稍等…` : "正在本机识别截图里的文字，请稍等几秒…") : (mst.active ? `正在调用 ${mst.model || "大模型"} 组织回答…` : "正在查看数据并组织回答…");
    const typingTag = mst.active ? `<span class="chat-local-tag llm">${visionOn && S.chatBusyAttachment ? "大模型视觉" : "大模型"} · ${esc(mst.model || "")}</span>` : `<span class="chat-local-tag">本地规则</span>`;
    const typing = S.chatBusy ? `<div class="chat-row assistant"><div class="chat-assistant-avatar" aria-hidden="true"><svg viewBox="0 0 48 48"><path d="M5 37 19 13l8 14 5-8 11 18H5Z" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/><circle cx="36" cy="12" r="4" fill="currentColor"/></svg></div><div class="chat-assistant-main"><div class="chat-author">边坡智析 AI 助手 ${typingTag}</div><div class="chat-bubble assistant typing-bubble"><span class="typing-dots"><i></i><i></i><i></i></span><span>${busyText}</span></div></div></div>` : "";
    let body;
    if (S.chatLoadingConversation) body = `<div class="chat-loading"><span class="spinner"></span> 正在载入对话…</div>`;
    else if (!msgs.length && !S.chatBusy) body = renderChatWelcome();
    else body = `<div class="chat-date-chip">今天</div>${msgs.map(renderChatMessage).join("")}${typing}`;
    const att = S.chatAttachment;
    const attachmentHtml = att ? `<div class="chat-compose-attachment"><img src="${esc(att.dataUrl)}" alt="待发送截图"><div><b>${esc(att.filename)}</b><small>${visionOn ? "已添加截图 · 发送后将用大模型视觉识别（截图会发给模型）" : "已添加截图 · 发送后将在本机 OCR 识别"}</small></div><button type="button" data-action="chat-attach-remove" title="移除截图">×</button></div>` : "";
    const errHtml = S.chatError ? `<div class="chat-error-bar">发送没有成功：${esc(S.chatError)}</div>` : "";
    const canSend = !S.chatBusy && Boolean((S.chatDraft || "").trim() || att);
    let statusSmall = "本地规则回答 · 可接入 DeepSeek、通义千问等大模型";
    let modelDot = "local";
    let disclaimer = "内容由本地 OCR 与规则生成，仅供课程演示 · 图片只在本机处理，不上传云端 · Enter 发送，Shift+Enter 换行";
    if (mst.active) {
      modelDot = "llm";
      if (visionOn && mst.local_endpoint) {
        statusSmall = `${mst.provider_label || "本地大模型"} · ${mst.model || ""} · 问题与截图都会发送给本机视觉模型`;
        disclaimer = "内容由本地大模型识别截图并生成，仅供参考 · 截图和文字会发送给本机模型进程 · Enter 发送，Shift+Enter 换行";
      } else if (visionOn) {
        statusSmall = `${mst.provider_label || "大模型"} · ${mst.model || ""} · 大模型视觉识图：截图与问题会发送给模型`;
        disclaimer = "截图由所配置的视觉大模型识别，内容仅供参考 · 原始截图会发送给模型服务商，请勿上传敏感图片 · Enter 发送，Shift+Enter 换行";
      } else if (mst.local_endpoint) {
        statusSmall = `${mst.provider_label || "本地大模型"} · ${mst.model || ""} · 文字只发给本机模型，截图仅本机 OCR`;
        disclaimer = "内容由本地大模型结合本地工具结果生成，仅供参考 · 原始截图只在本机 OCR，不会上传云端 · Enter 发送，Shift+Enter 换行";
      } else {
        statusSmall = `${mst.provider_label || "大模型"} · ${mst.model || ""} · 问题和 OCR 文字会发送给模型，截图不直接上传`;
        disclaimer = "内容由大模型结合本地工具结果生成，仅供参考 · 原始截图只在本机 OCR；问题和识别文字会发送给所配置的模型服务 · Enter 发送，Shift+Enter 换行";
      }
    } else if (mst.configured) {
      statusSmall = "模型已配置但未启用 · 当前由本地规则回答";
      modelDot = "ready";
    }
    const modelButton = `<button class="chat-model-btn ${mst.active ? "on" : ""}" type="button" data-action="model-settings" title="配置要接入的大模型"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="4"/><path d="M9 9h6v6H9zM9 2v2M15 2v2M9 20v2M15 20v2M2 9h2M2 15h2M20 9h2M20 15h2"/></svg><span>${mst.active ? "模型已接入" : "模型设置"}</span></button>`;
    const modalHtml = S.modelSettingsOpen ? renderModelSettings() : "";
    return `<div class="chat-shell">
      <div class="chat-topbar">
        <div class="chat-model"><span class="chat-model-dot ${modelDot}"></span><div><b>边坡智析 AI 助手</b><small>${esc(statusSmall)}</small></div></div>
        <div class="chat-top-actions"><span class="pill gray">预警标准 ${esc(S.dashboard?.active_rule?.version || "v1")}</span>${modelButton}<button class="btn ghost small" type="button" data-action="reset-demo">清空全部数据</button></div>
      </div>
      <div class="chat-scroll" id="chat-scroll"><div class="chat-thread ${hasConversation ? "has-messages" : ""}">${body}</div></div>
      <div class="chat-composer-wrap">
        ${errHtml}
        <form class="chat-composer" id="chat-form" autocomplete="off">
          ${attachmentHtml}
          <div class="chat-compose-row">
            <input type="file" id="chat-file" accept="image/png,image/jpeg,image/webp,image/bmp,.png,.jpg,.jpeg,.webp,.bmp" hidden>
            <button class="chat-round-btn attach" type="button" data-action="chat-pick-file" title="上传或粘贴截图" aria-label="上传截图">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20.5 11.5 12 20a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7L10 17.5a1.7 1.7 0 0 1-2.4-2.4l8-8"/></svg>
            </button>
            <textarea id="chat-input" rows="1" placeholder="给边坡智析发送消息…" ${S.chatBusy ? "disabled" : ""}>${esc(S.chatDraft || "")}</textarea>
            <button class="chat-send-btn" type="submit" aria-label="发送" title="发送" ${canSend ? "" : "disabled"}>${S.chatBusy ? `<span class="spinner"></span>` : `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M6 11l6-6 6 6"/></svg>`}</button>
          </div>
        </form>
        <div class="chat-disclaimer">${esc(disclaimer)}</div>
      </div>
    </div>${modalHtml}`;
  }

  async function loadChatConversations() {
    try {
      S.chatConversations = (await api("/api/chat/conversations")).items || [];
    } catch (_) { S.chatConversations = []; }
    renderChatHistorySide();
  }

  function newChat() {
    if (S.chatBusy) return;
    S.page = "chat";
    S.chatConversationId = null;
    S.chatMessages = [];
    S.chatDraft = "";
    S.chatAttachment = null;
    S.chatBusy = false;
    S.chatBusyAttachment = false;
    S.chatError = "";
    render();
  }

  async function openChatConversation(id) {
    if (S.chatBusy) return;
    S.chatLoadingConversation = true;
    S.chatError = "";
    S.page = "chat";
    render();
    try {
      const res = await api(`/api/chat/conversations/${id}`);
      S.chatConversationId = res.conversation.id;
      S.chatMessages = res.conversation.messages || [];
      S.chatDraft = "";
      S.chatAttachment = null;
    } catch (err) { S.chatError = err.message; toast(err.message, "error"); }
    finally { S.chatLoadingConversation = false; render(); }
  }

  async function prepareChatAttachment(file) {
    if (!file || S.chatBusy) return;
    const name = file.name || "粘贴的截图.png";
    const okType = /^image\/(png|jpe?g|webp|bmp)$/i.test(file.type || "") || /\.(png|jpe?g|webp|bmp)$/i.test(name);
    if (!okType) { S.chatError = "请添加 PNG、JPG、WebP 或 BMP 图片。"; toast(S.chatError, "error"); render(); return; }
    const maxBytes = (S.config?.max_upload_mb || 8) * 1024 * 1024;
    if (file.size > maxBytes) { S.chatError = `图片太大了，请压缩到 ${Math.round(maxBytes / 1024 / 1024)} MB 以内。`; toast(S.chatError, "error"); render(); return; }
    try {
      const dataUrl = await fileToDataUrl(file);
      S.chatAttachment = { filename: name, dataUrl, size: file.size };
      S.chatError = "";
      render();
    } catch (err) { S.chatError = err.message; toast(err.message, "error"); render(); }
  }

  async function sendChat(textOverride = null) {
    if (S.chatBusy) return;
    const input = $("#chat-input");
    const text = String(textOverride !== null ? textOverride : (input ? input.value : S.chatDraft) || "").trim();
    const attachment = S.chatAttachment;
    if (!text && !attachment) return;
    const tempId = `tmp-${Date.now()}`;
    const optimistic = {
      id: tempId, role: "user", content: text || "请帮我识别这张截图", created_at: new Date().toISOString(),
      meta: attachment ? { attachment: { filename: attachment.filename, preview_url: attachment.dataUrl } } : {},
    };
    S.chatMessages.push(optimistic);
    S.chatDraft = "";
    S.chatAttachment = null;
    S.chatBusy = true;
    S.chatBusyAttachment = Boolean(attachment);
    S.chatError = "";
    render();
    try {
      const body = { conversation_id: S.chatConversationId, message: text };
      if (attachment) body.attachment = { filename: attachment.filename, data_url: attachment.dataUrl };
      const res = await api("/api/chat", { method: "POST", body });
      S.chatConversationId = res.conversation.id;
      S.chatMessages = res.conversation.messages || [];
      S.chatConversations = (await api("/api/chat/conversations")).items || [];
      await refreshCore();
    } catch (err) {
      S.chatMessages = S.chatMessages.filter(m => m.id !== tempId);
      S.chatDraft = text;
      S.chatAttachment = attachment;
      S.chatError = err.message;
      toast(`发送失败：${err.message}`, "error");
    } finally {
      S.chatBusy = false;
      S.chatBusyAttachment = false;
      render();
    }
  }

  async function runChatAction(el) {
    const type = el.dataset.type;
    if (type === "navigate") { await navigate(el.dataset.page); return; }
    if (type === "open_run") { await openRun(Number(el.dataset.id)); return; }
    if (type === "open_local") {
      try {
        const res = await api(`/api/local/${el.dataset.id}`);
        S.localAnalysis = res.analysis;
        S.localDrafts = (res.analysis.draft_records || []).map(x => ({ ...x }));
        S.localError = "";
        await navigate("interfaces");
        window.setTimeout(() => document.getElementById("local-analyzer")?.scrollIntoView({ behavior: "smooth", block: "start" }), 120);
      } catch (err) { toast(err.message, "error"); }
    }
  }

  /* ============================================================
   * Overview
   * ============================================================ */
  function renderEmptyOverview(d) {
    const st = d.stats;
    const hasLocal = (st.local_image_records || 0) > 0;
    const steps = [
      { n: "01", page: "interfaces", cls: "next", title: "上传并识别截图", desc: "点击、拖入或 Ctrl+V 粘贴一张监测软件截图。当前识图方式可以是本机 OCR，也可以是已启用的大模型视觉。", go: "去上传截图" },
      { n: "02", page: "interfaces", title: "核对草稿并确认", desc: "检查测点、指标、数值、单位和时间，可修改、删除或手动补录。只有你确认后，读数才会写入观测库。", go: "查看待核对草稿" },
      { n: "03", page: "data", title: "查看数据、继续提问", desc: "「查看数据」只显示你实际上传并确认的读数；回到 AI 助手可以询问用法、预警标准或当前已保存的数据。", go: "去查看数据" },
    ];
    return `
      <section class="hero">
        <div>
          <div class="hero-kicker">${hasLocal ? "你的数据 · 从识图确认到趋势与风险分析" : "空白项目 · 只使用你自己上传的数据"}</div>
          <h2>${hasLocal ? "识图读数已入库，<br><em>继续看趋势、做分析</em>" : "从第一张监测截图开始，<br><em>识别、核对、再入库</em>"}</h2>
          <p>${hasLocal ? `你已经确认了 ${st.local_image_records || 0} 条识图读数。现在可以打开「看趋势」按测点查看累计位移变化、对照预警线，并在「智能分析」中运行风险研判。` : "项目不预置任何截图、示例读数或教学仿真序列。上传一张监测软件截图后，系统会用当前识图方式读出文字与读数草稿；你核对确认后，它才会成为项目里的第一条数据。"}</p>
          <div class="hero-tags"><span>0 张预置截图</span><span>0 条预置观测</span><span>已确认识图读数 ${st.local_image_records || 0} 条</span><span>人工确认后才入库</span></div>
        </div>
        <div class="hero-side">
          <button class="hero-btn" data-action="navigate" data-page="${hasLocal ? "trend" : "interfaces"}">${hasLocal ? "查看趋势分析" : "上传第一张截图"} <span>→</span></button>
          <button class="hero-btn secondary" data-action="navigate" data-page="chat">和 AI 助手聊聊</button>
        </div>
      </section>
      <div class="data-summary">
        <div class="mini-stat"><span>已上传识图</span><b>${st.local_analyses || 0}<small>次</small></b></div>
        <div class="mini-stat"><span>已确认读数</span><b>${st.local_image_records || 0}<small>条</small></b></div>
        <div class="mini-stat"><span>风险分析</span><b>${st.risk_runs}<small>次</small></b></div>
        <div class="mini-stat"><span>处理工单</span><b>${st.work_orders}<small>张</small></b></div>
      </div>
      <section class="panel start-guide">
        <div class="guide-head">
          <div><div class="guide-kicker">从这里开始</div><h3>三步建立你自己的数据</h3><p>没有预置内容，也不需要先看懂演示数据。上传一张真实截图就可以开始。</p></div>
          <button class="btn ghost small" data-action="navigate" data-page="chat">回到 AI 助手 →</button>
        </div>
        <div class="grid three mt-16">${steps.map(s => `<button class="guide-step ${s.cls || ""}" data-action="navigate" data-page="${s.page}"><span class="guide-step-top"><span class="guide-num">${s.n}</span></span><b>${s.title}</b><p>${s.desc}</p><span class="guide-go">${s.go} →</span></button>`).join("")}</div>
      </section>
      <section class="panel panel-pad mt-24">
        <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>当前状态</h3><div class="panel-sub">只保留运行所需的默认预警标准配置，不包含任何业务数据</div></div><span class="pill teal">空白项目</span></div>
        <div class="notice info"><b>已移除预置内容：</b>4 张论文截图及其离线分析、截图抽取的读数和教学仿真时序均不再初始化。趋势与风险分析在缺少连续监测数据时会保持空状态，不会用虚构数据给出结论。</div>
        <div class="small-text muted mt-12" style="line-height:1.9">默认预警标准 <b>${esc(d.active_rule.version)}</b> 只是判定参数，可继续用于核对读数；它不代表已经存在监测数据，也不构成真实矿山预警依据。</div>
      </section>`;
  }

  function renderOverview() {
    const d = S.dashboard, st = d.stats, rule = d.active_rule;
    if (!d.evidence.length) return renderEmptyOverview(d);
    const analyzedText = st.evidence_analyzed === st.evidence_total ? "4 张截图均已看懂" : `还有 ${st.evidence_total - st.evidence_analyzed} 张待看`;
    const evidenceCards = d.evidence.map(item => `
      <div class="evidence-mini" data-action="open-evidence" data-id="${esc(item.id)}">
        <div class="evidence-mini-img"><img src="${esc(item.image_url)}" alt="${esc(item.short_title)}"><span>${esc(item.figure)}</span></div>
        <div class="evidence-mini-body"><b>${esc(item.short_title)}</b><small>${item.dataset_count} 类可读信息 · 点击查看</small></div>
      </div>`).join("");
    const activity = d.recent_runs.length ? d.recent_runs.map(run => {
      const isRisk = run.kind === "risk_assessment";
      const action = isRisk ? `data-action="open-run" data-id="${run.id}"` : `data-action="open-evidence" data-id="${esc(run.result_summary?.evidence_id || "fig09")}"`;
      return `<div class="activity-item" ${action}>
        <div class="activity-ico ${isRisk ? "risk" : ""}">${isRisk ? "析" : "看"}</div>
        <div class="activity-main"><b>${esc(run.title)}</b><small>${isRisk ? "按预警标准 " + esc(run.rule_version || "—") + " 分析" : "看懂软件截图并整理信息"} · ${fmtTime(run.created_at)}</small></div>
        <div class="activity-side">${isRisk ? levelPill(run.risk_level || "none") : `<span class="pill teal">已看懂</span>`}<small>${esc(RUN_STATUS[run.status] || run.status)}</small></div>
      </div>`;
    }).join("") : `<div class="empty-state"><div class="empty-ico">看</div><b>还没有记录，按上方路线开始吧</b></div>`;
    const cum = rule.cumulative_thresholds_mm, rate = rule.rate_thresholds_mm_per_day;
    const guides = [
      { page: "interfaces", title: "看懂界面", desc: "看看 AI 怎么读真实监测软件截图；也可以上传或粘贴一张新截图，本机马上识别。", go: "去看截图 / 上传" },
      { page: "data", title: "查看数据", desc: "看看从截图里读出的信息如何整理成数据，真实示例和演示数据分得清。", go: "去查数据" },
      { page: "trend", title: "看变化", desc: "看某个测点的位移一天天怎么变，再和稳定区域比一比。", go: "看趋势图" },
      { page: "decision", title: "让 AI 分析", desc: "选一个场景点「开始分析」，看它怎么判断风险、给出处理建议。", go: "去分析" },
      { page: "work", title: "处理并改进", desc: "批准处理、反馈结果；一次误报会让预警标准自动提出改进方案。", go: "看处理与改进" },
    ];
    const guideDone = [
      S.visited.has("interfaces") || st.risk_runs > 0 || st.rule_versions > 1,
      S.visited.has("data") || st.risk_runs > 0 || st.rule_versions > 1,
      S.visited.has("trend") || st.risk_runs > 0 || st.rule_versions > 1,
      st.risk_runs > 0,
      d.proposals.length > 0 || st.rule_versions > 1,
    ];
    const completedSteps = guideDone.filter(Boolean).length;
    const nextIdx = guideDone.findIndex(x => !x);
    const nextGuide = nextIdx >= 0 ? guides[nextIdx] : guides[4];
    const guideCards = guides.map((g, i) => `
      <button class="guide-step ${guideDone[i] ? "done" : ""} ${i === nextIdx ? "next" : ""}" data-action="navigate" data-page="${g.page}">
        <span class="guide-step-top">
          <span class="guide-num">${guideDone[i] ? "✓" : `0${i + 1}`}</span>
          ${i === nextIdx ? `<span class="guide-now">建议下一步</span>` : guideDone[i] ? `<span class="guide-done">已完成</span>` : ""}
        </span>
        <b>${g.title}</b>
        <p>${g.desc}</p>
        <span class="guide-go">${guideDone[i] ? "再看一次" : g.go} →</span>
      </button>`).join("");
    return `
      <section class="hero">
        <div>
          <div class="hero-kicker">露天煤矿边坡监测 · 图片智能分析演示</div>
          <h2>把监测截图交给 AI，<br><em>看懂它、分析它、给出建议</em></h2>
          <p>这是一个约 3 分钟就能体验完的演示：AI 先从真实软件截图中读出信息，再整理数据、判断有没有风险；你批准并反馈结果后，它还能把预警标准改得更准。不用懂技术术语，跟着下面的路线走就行。</p>
          <div class="hero-tags"><span>4 张真实软件截图</span><span>${st.observation_total} 条数据，来源分明</span><span>支持上传新截图 · 本机识别</span><span>预警仅作课程演示</span></div>
        </div>
        <div class="hero-side">
          <button class="hero-btn" data-action="navigate" data-page="${nextGuide.page}">${completedSteps >= 5 ? "回顾第 5 步：处理与改进" : `从第 ${nextIdx + 1} 步开始：${nextGuide.title}`} <span>→</span></button>
          <button class="hero-btn secondary" data-action="navigate" data-page="decision">我熟悉了，直接让 AI 分析</button>
        </div>
      </section>

      <section class="panel start-guide">
        <div class="guide-head">
          <div>
            <div class="guide-kicker">第一次使用？跟着走</div>
            <h3>5 步看懂整个系统</h3>
            <p>${completedSteps >= 5 ? "这一轮流程已经完成。你可以继续上传新数据；右上角「清空全部数据」会恢复空白项目。" : "不知道从哪开始？直接点下面亮着的那一步。每页顶部还会告诉你这一页要看什么、下一步去哪里。"}</p>
          </div>
          <div class="guide-progress-wrap"><span>体验进度 <b>${completedSteps}</b> / 5</span><div class="guide-progress"><i style="width:${completedSteps * 20}%"></i></div></div>
        </div>
        <div class="guide-steps">${guideCards}</div>
      </section>

      <section class="stat-grid">
        <div class="stat-card" style="--stat:#0d9488;--stat-soft:#ccfbf1"><div class="stat-label"><i></i>已看懂的界面</div><div class="stat-val">${st.evidence_analyzed}<small>/ ${st.evidence_total} 张</small></div><div class="stat-foot"><b>${analyzedText}</b></div></div>
        <div class="stat-card" style="--stat:#0284c7;--stat-soft:#e0f2fe"><div class="stat-label"><i></i>整理好的数据</div><div class="stat-val">${st.observation_total}<small>条</small></div><div class="stat-foot"><b>${st.screenshot_observations}</b> 条从截图读出 · ${st.simulated_observations} 条教学演示${st.local_image_records ? ` · <b>${st.local_image_records}</b> 条识图确认` : ""}</div></div>
        <div class="stat-card" style="--stat:#4f46e5;--stat-soft:#e0e7ff"><div class="stat-label"><i></i>已做风险分析</div><div class="stat-val">${st.risk_runs}<small>次</small></div><div class="stat-foot"><b>看变化 · 做对比 · 给建议</b></div></div>
        <div class="stat-card" style="--stat:#ea580c;--stat-soft:#ffedd5"><div class="stat-label"><i></i>已生成处理工单</div><div class="stat-val">${st.work_orders}<small>张</small></div><div class="stat-foot"><b>${st.awaiting_feedback}</b> 张等你反馈结果</div></div>
        <div class="stat-card" style="--stat:#7c3aed;--stat-soft:#ede9fe"><div class="stat-label"><i></i>待确认的改进建议</div><div class="stat-val">${st.pending_proposals}<small>项</small></div><div class="stat-foot"><b>${st.rule_versions}</b> 个预警标准 · 当前 ${esc(rule.version)}</div></div>
      </section>

      <div class="grid two mt-24">
        <div class="stack">
          <section class="panel panel-pad">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>先看：真实监测软件长什么样</h3><div class="panel-sub">这 4 张图来自公开论文中已部署的煤矿边坡监测系统，不是我们画的示意图</div></div><button class="btn secondary small" data-action="navigate" data-page="interfaces">去看界面 →</button></div>
            <div class="evidence-grid">${evidenceCards}</div>
          </section>
          <section class="panel panel-pad">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>刚才发生了什么</h3><div class="panel-sub">按时间倒序，点一条就能查看当时看到了什么、怎么判断的</div></div><button class="btn ghost small" data-action="navigate" data-page="decision">去分析 →</button></div>
            <div class="activity">${activity}</div>
          </section>
        </div>
        <div class="stack">
          <section class="panel panel-pad">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>当前使用的预警标准</h3><div class="panel-sub">位移超过哪条线，就给出哪种颜色的提醒</div></div><span class="pill teal">${esc(rule.version)}</span></div>
            <p class="rule-explain">系统同时看两个指标：<b>累计位移</b>（总共移动了多少毫米）和<b>一天变化</b>（最近一天移动了多少毫米）。任一指标超过对应颜色的数值，就会触发提醒。</p>
            <table class="rule-mini-table">
              <thead><tr><th></th><th style="color:#3b82f6">蓝色提醒</th><th style="color:#a16207">黄色提醒</th><th style="color:#c2410c">橙色提醒</th><th style="color:#b91c1c">红色提醒</th></tr></thead>
              <tbody>
                <tr><th>累计位移 mm</th><td class="blue">${cum.blue}</td><td class="yellow">${cum.yellow}</td><td class="orange">${cum.orange}</td><td class="red">${cum.red}</td></tr>
                <tr><th>一天变化 mm</th><td class="blue">${rate.blue}</td><td class="yellow">${rate.yellow}</td><td class="orange">${rate.orange}</td><td class="red">${rate.red}</td></tr>
              </tbody>
            </table>
            <div class="rule-plain mt-12">
              <div><span>连续达到才提醒</span><b class="${rule.persistence?.enabled ? "on" : ""}">${rule.persistence?.enabled ? `已启用 · 连续 ${rule.persistence.min_consecutive} 次` : "未启用 · 看一次就算"}</b></div>
              <div><span>多个传感器互相印证</span><b class="${rule.corroboration?.enabled ? "on" : ""}">${rule.corroboration?.enabled ? "已启用 · 橙色/红色需要" : "未启用 · 单个测点即可"}</b></div>
            </div>
            <div class="notice warn mt-12" style="font-size:11.5px">这是一套<b>教学演示标准</b>，用来展示系统怎么工作，并不是矿山正式规定，也不能用于真实灾害预警。</div>
            <details class="glossary mt-12"><summary>几个词看不懂？点这里</summary>
              <ul>
                <li><b>真实界面：</b>公开论文里已投入使用的软件截图，不是我们自己画的。</li>
                <li><b>教学演示数据：</b>为了让趋势图有内容而模拟的数据，不是真实矿山监测结果。</li>
                <li><b>预警标准：</b>什么情况下给蓝色、黄色、橙色或红色提醒的规则。</li>
                <li><b>多个传感器互相印证：</b>同一片坡面的地表位移和深部位移等不同设备都出现异常。</li>
              </ul>
            </details>
          </section>
          <section class="panel panel-pad">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>这些图和数据的来源</h3></div></div>
            <p class="small-text muted" style="margin:0;line-height:1.9">4 张软件截图取自开放获取论文中已经部署的煤矿边坡监测预警系统（Fig. 8/9/12/13），仅用于课程学习并注明出处。<b style="color:#b45309">用于趋势和预警的连续数字是教学演示数据，不是真实矿山数据。</b></p>
            <div class="flex mt-12"><a class="btn ghost small" href="https://pmc.ncbi.nlm.nih.gov/articles/PMC12728187/" target="_blank" rel="noopener">查看论文来源 ↗</a></div>
          </section>
        </div>
      </div>`;
  }

  function howto(title, text, buttonLabel = "", page = "") {
    const button = buttonLabel && page ? `<button class="btn primary small" data-action="navigate" data-page="${page}">${esc(buttonLabel)} →</button>` : "";
    return `<section class="panel page-help"><div class="help-ico">?</div><div class="help-copy"><b>${esc(title)}</b><p>${esc(text)}</p></div>${button}</section>`;
  }

  /* ============================================================
   * Interfaces
   * ============================================================ */
  const LOCAL_METRICS = [
    ["cumulative_displacement_mm", "累计位移", "mm"],
    ["displacement_rate_mm_per_day", "变化速度", "mm/d"],
    ["crack_width_mm", "裂缝宽度", "mm"],
    ["rainfall_mm", "降雨量", "mm"],
  ];

  async function loadLocalHistory() {
    try {
      const res = await api("/api/local/history");
      S.localHistory = res.items || [];
    } catch (err) {
      S.localHistory = [];
    }
  }

  function localDraftTime(value) {
    const s = String(value || "");
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(s)) return s.slice(0, 16);
    const now = new Date();
    return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }

  function localDraftRow(r, idx) {
    const opts = LOCAL_METRICS.map(([key, label]) => `<option value="${key}" ${key === r.metric ? "selected" : ""}>${label}</option>`).join("");
    const assumed = r.unit_assumed && !r.confirmed ? `<span class="unit-warn" title="截图里没有看清单位，先按常见单位填好，请核对">单位待核对</span>` : "";
    return `<tr data-local-row="${esc(r.temp_id)}">
      <td><input class="draft-input id" data-draft-field="point_id" data-temp-id="${esc(r.temp_id)}" value="${esc(r.point_id)}" maxlength="40" aria-label="测点编号"></td>
      <td><input class="draft-input name" data-draft-field="point_name" data-temp-id="${esc(r.temp_id)}" value="${esc(r.point_name)}" maxlength="80" aria-label="测点名称"></td>
      <td><select class="draft-input metric" data-draft-field="metric" data-temp-id="${esc(r.temp_id)}" aria-label="指标">${opts}</select></td>
      <td><input class="draft-input value" data-draft-field="value" data-temp-id="${esc(r.temp_id)}" type="number" step="any" value="${esc(r.value)}" aria-label="数值"></td>
      <td><span class="unit-chip">${esc(r.unit)}</span>${assumed}</td>
      <td><input class="draft-input time" data-draft-field="observed_at" data-temp-id="${esc(r.temp_id)}" type="datetime-local" value="${esc(localDraftTime(r.observed_at))}" aria-label="测量时间"></td>
      <td>${r.confidence ? `<span class="conf-mini">${percent(r.confidence)}</span>` : `<span class="muted">人工补录</span>`}</td>
      <td><button type="button" class="icon-btn" title="删除这一条" data-action="local-remove-draft" data-temp-id="${esc(r.temp_id)}">×</button></td>
    </tr>`;
  }

  function renderLocalReadonlyRecords(a) {
    return `<div class="table-wrap"><table class="data-table local-readonly"><thead><tr><th>测点编号</th><th>测点名称</th><th>测的是什么</th><th>读数</th><th>单位</th><th>测量时间</th><th>识别把握</th></tr></thead><tbody>${a.records.map(r => `<tr><td class="strong mono">${esc(r.point_id)}</td><td>${esc(r.point_name)}</td><td>${esc((LOCAL_METRICS.find(m => m[0] === r.metric) || [])[1] || r.metric)}</td><td class="num">${esc(r.value)}</td><td>${esc(r.unit)}</td><td>${esc(fmtTime(r.observed_at))}</td><td>${r.confidence ? percent(r.confidence) : "人工补录"}</td></tr>`).join("")}</tbody></table></div>`;
  }

  function renderLocalAnalyzer() {
    const a = S.localAnalysis;
    const busy = S.localBusy;
    const history = S.localHistory || [];
    const mst = S.modelStatus || {};
    const visionConfigured = Boolean(mst.active && mst.vision_active);
    let resultHtml = "";
    if (S.localError) resultHtml += `<div class="notice danger mt-16"><b>这次没识别成功：</b>${esc(S.localError)}</div>`;
    if (a) {
      const an = a.analysis || {};
      const confirmed = a.status === "confirmed";
      const mode = an.recognition_mode || "local_ocr";
      const usedVision = mode === "llm_vision";
      const usedFallback = mode === "local_fallback";
      const donePill = usedVision ? `<span class="pill blue lg">大模型视觉识别完成</span>` : usedFallback ? `<span class="pill orange lg">本机 OCR 兜底完成</span>` : `<span class="pill teal lg">本机识别完成</span>`;
      const privacyStat = usedVision
        ? `<span>${an.privacy === "local_model" ? "📷 图片发给了本机运行的模型" : "📤 截图已发给所配置的模型服务"}</span>`
        : usedFallback ? `<span>⚠ 大模型识图失败，图片改由本机处理</span>` : `<span>🔒 只在本机处理，不联网、不上传云端</span>`;
      const drafts = S.localDrafts || [];
      const rowsHtml = drafts.map(localDraftRow).join("");
      const caps = (an.capabilities || []).map(x => `<span class="tag">${esc(x)}</span>`).join("");
      const ocrLines = (an.lines || []).map(l => `<div class="ocr-line"><span>${esc(l.text)}</span><small>${percent(l.confidence)}</small></div>`).join("");
      const others = an.other_readings || [];
      const otherHtml = others.length ? `<div class="other-readings mt-16"><div class="sub-title">其他监测项（模型识别结果 · 仅供查看）</div><div class="small-text muted mt-8" style="line-height:1.8">下面这些读数也已识别出来，但当前可保存/预警的指标只有累计位移、变化速度、裂缝宽度、降雨量四类。其他指标暂存展示，不会自动加入可保存草稿。</div><div class="table-wrap mt-8"><table class="data-table other-readings-table"><thead><tr><th>监测项</th><th>测点 / 对象</th><th>数值</th><th>单位</th><th>时间</th><th>把握</th><th>原文依据</th></tr></thead><tbody>${others.map(o => `<tr><td class="strong">${esc(o.metric_label)}</td><td>${esc([o.point_id, o.point_name].filter(Boolean).join(" · ") || "—")}</td><td class="num">${esc(o.value)}</td><td>${esc(o.unit || "未标注")}</td><td>${o.time_from_image ? esc(fmtTime(o.observed_at)) : "图中未识别"}</td><td>${percent(o.confidence || 0)}</td><td>${esc(o.raw_text || "—")}</td></tr>`).join("")}</tbody></table></div></div>` : "";
      const ruleChecks = (a.rule_checks || []).map(c => `<span class="pill ${esc(c.level)}">${esc(c.point_id)} · ${esc(c.metric_label)} ${esc(c.value)} ${esc(c.unit)} → ${esc(c.label)}${c.threshold !== null && c.threshold !== undefined ? `（达到${esc(levelMeta(c.level).short)}线 ${esc(c.threshold)} ${esc(c.unit)}）` : ""}</span>`).join("");
      const editor = confirmed
        ? `<div class="notice ok mt-16"><b>已保存到「查看数据」：</b>${a.confirmed_count} 条读数已经人工确认，数据来源标为“识图确认”，可以随时回查。</div>
           ${a.rule_checks?.length ? `<div class="local-checks"><b>按当前预警标准 ${esc(a.rule_checks[0].rule_version)} 先看一眼：</b><div class="flex mt-8">${ruleChecks}</div><p>这只是一张截图上的单次读数初筛，不能代替连续观测、多个传感器比较和正式预警判断。</p></div>` : ""}
           ${renderLocalReadonlyRecords(a)}`
        : `<div class="sub-title mt-16">第 3 步：核对识别出的读数草稿（可以改，确认后才入库）</div>
           ${drafts.length ? `<div class="table-wrap"><table class="data-table local-draft-table"><thead><tr><th>测点编号</th><th>测点名称</th><th>测的是什么</th><th>数值</th><th>单位</th><th>测量时间</th><th>识别把握</th><th></th></tr></thead><tbody>${rowsHtml}</tbody></table></div>` : `<div class="notice warn mt-8"><b>没有自动找到可保存的四类边坡读数。</b>${others.length ? `上方已识别到 ${others.length} 条其他监测项，它们暂不支持保存；` : ""}可以查看全部识别文字，或点“手动补一条读数”自行补录累计位移、变化速度、裂缝宽度或降雨量。</div>`}
           <div class="flex mt-12"><button class="btn secondary small" data-action="local-add-draft" ${busy ? "disabled" : ""}>＋ 手动补一条读数</button><button class="btn primary" data-action="local-confirm" ${busy || !drafts.length ? "disabled" : ""}>${busy === "confirm" ? `<span class="spinner"></span> 正在保存…` : `核对无误，保存 ${drafts.length} 条到数据`}</button><button class="btn ghost small" data-action="local-discard" ${busy ? "disabled" : ""}>丢弃这张图的结果</button></div>
           <div class="small-text muted mt-8">带“单位待核对”的条目表示截图里没看清单位，系统先按常见单位填好了，不一定对，请务必对照原图。每条读数都保留了原始识别文字，方便你核对。</div>`;
      resultHtml += `
        <div class="local-result-card mt-16">
          <div class="local-preview">
            <img src="${esc(a.image_url)}" alt="上传的截图预览">
            <div class="local-file-meta"><b>${esc(a.original_filename || "上传的截图")}</b><small>${esc(fmtTime(a.created_at))} · ${esc(a.analysis.engine_short || "本地 OCR")}</small></div>
          </div>
          <div class="local-summary">
            <div class="flex">${donePill}<span class="pill gray">${esc(an.category_label || "已识别文字")}</span>${confirmed ? `<span class="pill green">已保存 ${a.confirmed_count} 条</span>` : `<span class="pill orange">草稿待核对</span>`}</div>
            <p class="local-summary-text">${esc(an.summary || "")}</p>
            <div class="local-stats"><span>识别文字 <b>${an.token_count}</b> 段</span><span>平均把握 <b>${an.avg_confidence ? percent(an.avg_confidence) : "—"}</b></span><span>用时约 <b>${((an.total_ms || a.elapsed_ms || 0) / 1000).toFixed(1)} 秒</b></span>${privacyStat}</div>
            ${usedFallback ? `<div class="notice warn mt-8"><b>大模型识图没有成功：</b>${esc(an.fallback_reason || "未返回可用结果")}。已自动改用本机 OCR 兜底。</div>` : ""}
            ${caps ? `<div class="tag-list mt-8">${caps}</div>` : ""}
            <details class="local-ocr-details mt-12"><summary>第 2 步：查看识别出的全部文字（${(an.lines || []).length} 行）</summary><div class="ocr-lines">${ocrLines || '<span class="muted">没有识别到文字</span>'}</div></details>
          </div>
        </div>
        ${otherHtml}
        ${editor}
        <div class="notice neutral mt-12" style="font-size:11.5px">${(an.limitations || []).map(esc).join(" ")}</div>`;
    }
    const historyHtml = history.length ? `<div class="local-history"><span class="local-history-title">最近的识图记录</span>${history.map(h => `<button class="local-history-item ${a && a.id === h.id ? "active" : ""}" data-action="local-open" data-id="${h.id}"><span class="dot ${h.status === "confirmed" ? "ok" : "wait"}"></span><span><b>${esc(h.original_filename || "上传截图")}</b><small>${esc(fmtTime(h.created_at))} · ${h.status === "confirmed" ? `已保存 ${h.confirmed_count} 条` : "草稿待核对"}</small></span></button>`).join("")}</div>` : "";
    return `
      <section class="panel local-analyzer" id="local-analyzer">
        <div class="panel-head">
          <div><h3 class="panel-title"><span class="bar"></span>${visionConfigured ? "上传新截图，让接入的大模型识图" : "上传新截图，马上在本机识别"}</h3><div class="panel-sub">${visionConfigured ? `${esc(mst.provider_label || "大模型")} · ${esc(mst.model || "")} 将读取截图并抽取读数；原始截图会发送给模型 · 支持点击选择、拖入、Ctrl+V 粘贴` : "不用华为云，图片只留在这台电脑上 · 支持点击选择、拖入图片、Ctrl+V 粘贴截图"}</div></div>
          ${visionConfigured ? `<span class="pill blue lg">大模型视觉 · 截图会发给模型</span>` : `<span class="pill green lg">本地 OCR · 不联网</span>`}
        </div>
        <div class="upload-zone ${busy ? "busy" : ""}" id="local-drop" data-action="local-pick" role="button" tabindex="0" aria-label="选择或粘贴新截图">
          <input type="file" id="local-file" accept="image/png,image/jpeg,image/webp,image/bmp,.png,.jpg,.jpeg,.webp,.bmp" hidden>
          <div class="upload-ico">${busy ? `<span class="spinner"></span>` : "＋"}</div>
          <div class="upload-copy"><b>${busy ? (visionConfigured ? "正在调用大模型视觉识别图片中的文字和读数…" : "正在本机识别图片中的文字和读数…") : "点这里选择截图，或把图片拖进来 / Ctrl+V 粘贴"}</b><p>支持 PNG、JPG、WebP、BMP，最大 ${Math.round((S.config?.max_upload_mb || 8))} MB · ${visionConfigured ? "大模型识图通常需要数秒到数十秒" : "常见软件截图几秒出结果"}</p></div>
          <span class="pill ${visionConfigured ? "blue" : "teal"}">${visionConfigured ? "截图会发给模型" : "不上传云端"}</span>
        </div>
        ${resultHtml}
        ${historyHtml}
      </section>`;
  }

  function fileToDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error("读取图片失败，请重新选择文件。"));
      reader.readAsDataURL(file);
    });
  }

  async function analyzeLocalFile(file) {
    if (S.localBusy || !file) return;
    const name = file.name || "粘贴的截图.png";
    const okType = /^image\/(png|jpe?g|webp|bmp)$/i.test(file.type || "") || /\.(png|jpe?g|webp|bmp)$/i.test(name);
    if (!okType) {
      S.localError = "这个文件不是支持的图片格式，请选择 PNG、JPG、WebP 或 BMP。";
      render();
      return;
    }
    const maxBytes = (S.config?.max_upload_mb || 8) * 1024 * 1024;
    if (file.size > maxBytes) {
      S.localError = `图片太大了（${(file.size / 1024 / 1024).toFixed(1)} MB），请压缩到 ${Math.round(maxBytes / 1024 / 1024)} MB 以内。`;
      render();
      return;
    }
    S.localBusy = true;
    S.localError = "";
    S.localAnalysis = null;
    S.localDrafts = [];
    render();
    try {
      const dataUrl = await fileToDataUrl(file);
      const res = await api("/api/local/analyze", { method: "POST", body: { filename: name, data_url: dataUrl } });
      S.localAnalysis = res.analysis;
      S.localDrafts = (res.analysis.draft_records || []).map(x => ({ ...x }));
      await loadLocalHistory();
      await refreshCore();
      const n = S.localDrafts.length;
      toast(n ? `识别完成：读到 ${res.analysis.analysis.token_count} 段文字，找到 ${n} 条读数草稿，请核对后再保存。` : `识别完成：读到 ${res.analysis.analysis.token_count} 段文字，没有自动找到读数，可手动补录。`, "success");
    } catch (err) {
      S.localError = err.message;
    } finally {
      S.localBusy = false;
      render();
    }
  }

  async function confirmLocalDrafts() {
    if (S.localBusy || !S.localAnalysis) return;
    const drafts = S.localDrafts || [];
    if (!drafts.length) return;
    for (const [i, r] of drafts.entries()) {
      if (!String(r.point_id || "").trim()) { toast(`第 ${i + 1} 条：请填写测点编号。`, "error"); return; }
      if (r.value === "" || !Number.isFinite(Number(r.value))) { toast(`第 ${i + 1} 条：请填写有效的数字读数。`, "error"); return; }
      if (!r.observed_at) { toast(`第 ${i + 1} 条：请选择测量时间。`, "error"); return; }
    }
    S.localBusy = "confirm";
    S.localError = "";
    render();
    try {
      const res = await api(`/api/local/${S.localAnalysis.id}/confirm`, { method: "POST", body: { records: drafts } });
      S.localAnalysis = res.analysis;
      S.localDrafts = [];
      await loadLocalHistory();
      await refreshCore();
      toast(`已保存 ${res.analysis.confirmed_count} 条读数到「查看数据」，来源标记为识图确认。`, "success");
    } catch (err) {
      S.localError = err.message;
      toast(err.message, "error");
    } finally {
      S.localBusy = false;
      render();
    }
  }

  async function openLocalHistory(id) {
    if (S.localBusy) return;
    try {
      const res = await api(`/api/local/${id}`);
      S.localAnalysis = res.analysis;
      S.localDrafts = (res.analysis.draft_records || []).map(x => ({ ...x }));
      S.localError = "";
      render();
      document.getElementById("local-analyzer")?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) { toast(err.message, "error"); }
  }

  async function discardLocalAnalysis() {
    const a = S.localAnalysis;
    if (!a || S.localBusy) return;
    if (!window.confirm("确定丢弃这张图的识别草稿吗？不会影响已经保存的数据。")) return;
    S.localBusy = "discard";
    render();
    try {
      await api(`/api/local/${a.id}/discard`, { method: "POST", body: {} });
      S.localAnalysis = null;
      S.localDrafts = [];
      S.localError = "";
      await loadLocalHistory();
      await refreshCore();
      toast("这次识图草稿已丢弃。", "success");
    } catch (err) { S.localError = err.message; toast(err.message, "error"); }
    finally { S.localBusy = false; render(); }
  }

  function renderInterfaces() {
    if (!S.evidence.length) {
      return `
        ${howto("这一页怎么用", "项目没有预置示例截图。请在上方上传、拖入或粘贴你自己的监测软件截图；系统会按当前识图方式（本机 OCR 或大模型视觉）生成可核对的读数草稿。确认后数据才会进入「查看数据」。", "下一步：查看数据", "data")}
        ${renderLocalAnalyzer()}
        <div class="notice neutral" style="font-size:11.5px">这里只展示你上传并确认的截图识图记录。预置的 4 张论文截图与离线分析已移除，不会再出现在项目中。</div>`;
    }
    let item = S.evidence.find(e => e.id === S.selectedEvidence) || S.evidence[0];
    S.selectedEvidence = item.id;
    const a = item.analysis || {};
    const meta = a._meta || {};
    const busyThis = S.busy === `analyze-${item.id}` || S.busy === "analyze-all";
    const tabs = S.evidence.map(e => `
      <button class="iface-tab ${e.id === item.id ? "active" : ""}" data-action="open-evidence" data-id="${esc(e.id)}">
        <span class="iface-thumb"><img src="${esc(e.image_url)}" alt="${esc(e.short_title)}"></span>
        <span class="iface-tab-text"><b>${esc(e.title)}</b><small>${esc(e.figure)} · ${e.dataset_count} 类可读信息 · ${e.status === "analyzed" ? "已看懂" : "还没看"}</small></span>
      </button>`).join("");
    const users = (a.primary_users || []).map(x => `<span class="tag">${esc(x)}</span>`).join("");
    const actions = (a.actions || []).map(x => `<span class="tag">${esc(x)}</span>`).join("");
    const regions = (a.ui_regions || []).map(r => `<div class="region-item"><b>${esc(r.name)}</b><p>${esc(r.description)}</p></div>`).join("");
    const datasets = (a.datasets || []).map(ds => `
      <div class="dataset">
        <div class="dataset-top"><span class="dataset-name">${esc(ds.name)}</span><span class="pill gray">记录方式：${esc(ds.granularity || "—")}</span></div>
        <p class="dataset-desc">${esc(ds.description || "")}</p>
        ${Array.isArray(ds.fields) && ds.fields.length ? `<table class="field-table"><thead><tr><th>页面上的字段 / 元素</th><th>是什么意思</th><th>数据类型</th></tr></thead><tbody>${ds.fields.map(f => `<tr><td>${esc(f.name)}</td><td>${esc(f.meaning || "")}</td><td>${esc(f.type || "")}</td></tr>`).join("")}</tbody></table>` : ""}
        ${ds.notes ? `<div class="dataset-note">注意：${esc(ds.notes)}</div>` : ""}
      </div>`).join("");
    const limits = (a.limitations || []).map(x => `<li>${esc(x)}</li>`).join("");
    return `
      ${howto("这一页怎么看", "有两种玩法：① 在最上面的「上传新截图」区，上传或粘贴任意监测软件截图，本机马上识别文字和读数；② 在下面选 4 张示例截图，看 AI 对功能、字段和数据集的详细解读。看完后去「查看数据」。", "下一步：查看数据", "data")}
      ${renderLocalAnalyzer()}
      <div class="iface-layout">
        <aside class="iface-list">
          ${tabs}
          <div class="notice info small-text" style="margin-top:4px"><b>4 张截图从哪来？</b><br>来自公开发表的已部署监测系统，仅用于课程学习并注明出处。当前是演示模式：分析结果已人工核对，不是实时现场数据。</div>
        </aside>
        <section class="panel iface-card">
          <div class="iface-banner">
            <div><h2>${esc(item.title)}</h2><div class="sub">${esc(item.target_system || "")} · ${esc(item.figure)} · PDF 第 ${item.pdf_page} 页</div></div>
            <div class="flex">
              ${analysisModePill(meta.analysis_mode || item.analysis_mode)}
              <button class="btn primary small" data-action="analyze-evidence" data-id="${esc(item.id)}" ${busyThis ? "disabled" : ""}>${busyThis ? `<span class="spinner"></span> AI 正在看图…` : "让 AI 重新看这张图"}</button>
            </div>
          </div>
          <div class="shot-frame"><img src="${esc(item.image_url)}" alt="${esc(item.title)}"></div>
          <div class="shot-caption"><span>来源：${esc(item.figure)}，Scientific Reports 15:44396 (2025)，DOI: 10.1038/s41598-025-28190-4</span><span>证据 SHA-256：${esc(item.sha256_short)} · ${esc(item.license || "")}</span></div>
          ${item.status !== "analyzed" ? `<div class="iface-body"><div class="notice warn">这张图还没分析，点右上角「让 AI 重新看这张图」开始。</div></div>` : `
          <div class="iface-body">
            <div class="flex between" style="align-items:flex-start;margin-bottom:10px">
              <div><div class="sub-title">AI 读懂了什么</div><p class="function-summary">${esc(a.function_summary || "")}</p></div>
              <span class="pill teal lg">识别把握 ${a.confidence ? percent(a.confidence) : "—"}</span>
            </div>
            <div class="grid two-even mt-16">
              <div><div class="sub-title">谁会用这个页面</div><div class="tag-list">${users || '<span class="muted">—</span>'}</div></div>
              <div><div class="sub-title">用户在这个页面能做什么</div><div class="tag-list">${actions || '<span class="muted">—</span>'}</div></div>
            </div>
            <div class="divider"></div>
            <div class="sub-title">页面分成哪几块</div>
            <div class="region-list">${regions}</div>
            <div class="divider"></div>
            <div class="flex between"><div class="sub-title">页面里能看到哪些数据（${(a.datasets || []).length} 类）</div><span class="small-text muted">把页面上的字段整理成清单</span></div>
            <details class="dataset-details">
              <summary>展开查看字段清单（共 ${(a.datasets || []).length} 类，给做数据设计的同学参考）</summary>
              ${datasets}
            </details>
            <div class="divider"></div>
            <div class="sub-title">从截图里读到了什么</div>
            ${renderExtractedRecords(a.extracted_records || [], item)}
            ${limits ? `<div class="notice warn mt-16"><b>这张图看不出的信息</b><ul style="margin:6px 0 0;padding-left:19px">${limits}</ul></div>` : ""}
            <details class="json-details mt-16"><summary>查看完整的原始分析结果（给技术人员看）</summary><pre class="json">${esc(JSON.stringify(a, null, 2))}</pre></details>
            <div class="small-text muted mt-12">生成时间 ${esc(fmtTime(meta.generated_at))} · ${esc(meta.model || analysisModeLabel(meta.analysis_mode))}</div>
          </div>`}
        </section>
      </div>`;
  }

  function renderExtractedRecords(records, item) {
    if (!Array.isArray(records) || !records.length) return `<div class="notice neutral">这张页面主要展示功能和数据类别，没有可直接抄录的数字记录。</div>`;
    const first = records[0];
    if (first && Object.prototype.hasOwnProperty.call(first, "x")) {
      return `<div class="table-wrap"><table class="data-table"><thead><tr><th>测点编号</th><th>测点名称</th><th>设备 / 测量时间</th><th>X 方向读数</th><th>Y 方向读数</th><th>Z 方向读数</th><th>单位</th></tr></thead><tbody>${records.map(r => `<tr><td class="mono" style="font-size:10.5px">${esc(r.point_id)}</td><td>${esc(r.point_name)}</td><td><span class="strong">${esc(r.device || "GNSS measurement points")}</span><br><span class="muted">${esc(fmtTime(r.observed_at))}</span></td><td class="num">${esc(r.x)}</td><td class="num">${esc(r.y)}</td><td class="num">${esc(r.z)}</td><td><span class="pill yellow">图上没写单位</span></td></tr>`).join("")}</tbody></table></div>
        <div class="notice info mt-12"><b>已整理入库：</b>${records.length} 行记录 × 3 个方向 = ${records.length * 3} 条读数。截图上没有写单位，所以单位留空并标记“单位缺失”，没有猜测。它们只是 X/Y/Z 原始读数，不能直接当作累计位移。</div>`;
    }
    return records.map(r => {
      if (r.entity_type === "alert_event_example") {
        return `<div class="dataset"><div class="dataset-top"><span class="dataset-name">从截图读出的预警弹窗示例</span><span class="pill orange">${esc(r.alert_level_text || r.alert_level)}</span></div>
          <table class="field-table"><tbody>
            <tr><td>预警时间</td><td>${esc(fmtTime(r.alert_time))}</td></tr>
            <tr><td>发生地点</td><td>${esc(r.location)}</td></tr>
            <tr><td>为什么提醒</td><td>${esc(r.content)}</td></tr>
          </tbody></table></div>`;
      }
      if (r.entity_type === "equipment_overview") {
        return `<div class="dataset"><div class="dataset-top"><span class="dataset-name">截图里能看到的设备类型</span><span class="pill gray">截图当时的状态</span></div><div class="tag-list">${(r.visible_device_types || []).map(x => `<span class="tag">${esc(x)}</span>`).join("")}</div><p class="dataset-desc mt-8">图中清晰可辨的 GNSS 状态：在线 ${esc(r.gnss_status?.online)} 台，离线 ${esc(r.gnss_status?.offline)} 台，提醒 ${esc(r.gnss_status?.warning)} 台。</p></div>`;
      }
      if (r.entity_type === "screen_capability") {
        return `<div class="dataset"><div class="dataset-top"><span class="dataset-name">这个页面能做什么</span><span class="pill teal">从截图功能整理</span></div>
          <div class="sub-title mt-8">画面上包含的视图</div><div class="tag-list">${(r.linked_views || []).map(x => `<span class="tag">${esc(x)}</span>`).join("")}</div>
          <div class="sub-title mt-12">可以直接做的分析</div><div class="tag-list">${(r.analytic_tools || []).map(x => `<span class="tag">${esc(x)}</span>`).join("")}</div></div>`;
      }
      return `<pre class="json">${esc(JSON.stringify(r, null, 2))}</pre>`;
    }).join("");
  }

  /* ============================================================
   * Data center
   * ============================================================ */
  async function loadObservations() {
    const params = new URLSearchParams({ limit: "300" });
    if (S.obsSource) params.set("source_kind", S.obsSource);
    if (S.obsQuery) params.set("q", S.obsQuery);
    S.obs = await api(`/api/observations?${params.toString()}`);
  }

  function renderData() {
    if (!S.obs) return `<div class="loading-panel"><div class="spinner"></div><span>正在查询观测数据…</span></div>`;
    const st = S.dashboard.stats;
    if (st.observation_total === 0) {
      return `
        ${howto("这一页怎么用", "这里只显示你实际上传、识别并人工确认后保存的读数。项目没有预置观测数据，所以现在是空的。", "去上传截图", "interfaces")}
        <div class="data-summary">
          <div class="mini-stat"><span>已上传识图</span><b>${st.local_analyses || 0}<small>次</small></b></div>
          <div class="mini-stat"><span>识图确认读数</span><b>${st.local_image_records || 0}<small>条</small></b></div>
          <div class="mini-stat"><span>当前显示</span><b>0<small>条数据</small></b></div>
          <div class="mini-stat"><span>预置业务数据</span><b>0<small>条</small></b></div>
        </div>
        <section class="panel"><div class="empty-state" style="padding:54px 22px"><div class="empty-ico">数</div><b>还没有已确认的数据</b><p>预置截图读数、教学仿真观测已全部移除。请先在「看懂界面」上传新截图，核对识别草稿并点击确认；只有确认后的读数才会进入这里。</p><button class="btn primary small" data-action="navigate" data-page="interfaces">上传并识别截图 →</button></div></section>`;
    }
    const rows = S.obs.items.map(r => {
      const isScreen = r.source_kind === "screenshot_extraction";
      const isLocal = r.source_kind === "local_image_ocr";
      const flag = r.quality_flag === "unit_missing" ? `<span class="pill yellow">图上未写单位</span>` :
        r.quality_flag === "suspect_jump" ? `<span class="pill orange">数值突然跳动</span>` :
        r.quality_flag === "simulated_replay" ? `<span class="pill yellow">教学演示数据</span>` :
        r.quality_flag === "ocr_confirmed" ? `<span class="pill green">人工已确认</span>` : `<span class="pill green">正常</span>`;
      const sourceLabel = isScreen ? "截图里读到的" : isLocal ? "识图确认" : "教学演示数据";
      const sourceNote = isScreen ? `来自 ${esc((S.evidence.find(e => e.id === r.evidence_id) || {}).figure || r.evidence_id)} 截图` : isLocal ? `来自上传截图 ${esc(r.evidence_id || "")}` : "";
      return `<tr>
        <td><span class="source-dot ${isScreen ? "screen" : isLocal ? "local" : "sim"}"></span><span class="strong">${sourceLabel}</span>${sourceNote ? `<br><span class="evidence-code">${sourceNote}</span>` : ""}</td>
        <td><span class="strong">${esc(r.point_name || r.point_id)}</span><br><span class="mono muted" style="font-size:10px">${esc(r.point_id)}</span></td>
        <td>${esc(r.sensor_type)}<br><span class="muted">${esc(r.zone)}</span></td>
        <td>${esc(METRIC_LABEL[r.metric] || r.metric)}</td>
        <td class="num" style="font-size:13px">${esc(r.value)}</td>
        <td>${r.unit ? esc(r.unit) : `<span class="muted">图上没写</span>`}</td>
        <td class="nowrap">${esc(fmtTime(r.observed_at))}</td>
        <td>${flag}</td>
        <td>${isScreen ? "从截图表格照录的原始读数" : isLocal ? "上传截图经 OCR / 视觉识图、人工核对后保存" : "为演示趋势而模拟，不是真实监测"}</td>
      </tr>`;
    }).join("");
    const tabDefs = [["", "全部数据", st.observation_total]];
    if (st.screenshot_observations) tabDefs.push(["screenshot_extraction", "截图里读到的", st.screenshot_observations]);
    if (st.simulated_observations) tabDefs.push(["simulated_replay", "连续教学序列", st.simulated_observations]);
    if (st.local_image_records || tabDefs.length === 1) tabDefs.push(["local_image_ocr", "识图确认", st.local_image_records || 0]);
    const tabs = tabDefs
      .map(([val, label, count]) => `<button class="${S.obsSource === val ? "active" : ""}" data-action="obs-source" data-value="${val}">${label}<span class="count">${count}</span></button>`).join("");
    const hasPresetTypes = st.screenshot_observations > 0 || st.simulated_observations > 0;
    const sourceNotice = hasPresetTypes
      ? `<div class="notice info" style="margin-bottom:14px"><b>数据来源：</b>当前包含界面截图抽取/连续序列数据与识图确认读数。识图确认的读数来自你上传的截图，仍需核对原图。</div>`
      : `<div class="notice info" style="margin-bottom:14px"><b>当前数据来源：</b>只有你上传截图后经本机 OCR 或大模型视觉识别、再人工确认保存的读数。项目没有预置示例读数或教学仿真数据。</div>`;
    const summaryHtml = hasPresetTypes
      ? `<div class="data-summary"><div class="mini-stat"><span>截图里读到的数据</span><b>${st.screenshot_observations}<small>条原始读数</small></b></div><div class="mini-stat"><span>连续序列数据</span><b>${st.simulated_observations}<small>条</small></b></div><div class="mini-stat"><span>识图确认</span><b>${st.local_image_records || 0}<small>条，来自你上传的截图</small></b></div><div class="mini-stat"><span>当前显示</span><b>${S.obs.total}<small>条数据</small></b></div></div>`
      : `<div class="data-summary"><div class="mini-stat"><span>已上传识图</span><b>${st.local_analyses || 0}<small>次</small></b></div><div class="mini-stat"><span>识图确认读数</span><b>${st.local_image_records || 0}<small>条</small></b></div><div class="mini-stat"><span>当前显示</span><b>${S.obs.total}<small>条数据</small></b></div><div class="mini-stat"><span>预置业务数据</span><b>0<small>条</small></b></div></div>`;
    return `
      ${howto("这一页怎么看", "这里能查到每一条已确认数据的来源、时间、指标和读数。项目没有预置数据，当前显示的读数都来自你上传截图后的识图与人工确认。", "返回上传截图", "interfaces")}
      ${summaryHtml}
      <section class="panel panel-pad">
        <div class="panel-head">
          <div><h3 class="panel-title"><span class="bar"></span>整理好的数据</h3><div class="panel-sub">每一条都有来源、时间和说明，可以筛选、搜索，也可以下载成表格</div></div>
          <a class="btn secondary small" href="/api/observations/export.csv">下载表格（CSV）↓</a>
        </div>
        ${sourceNotice}
        <div class="toolbar">
          <div class="segmented">${tabs}</div>
          <form class="search-box" id="obs-search-form"><span class="muted">⌕</span><input id="obs-q" type="search" placeholder="搜测点、编号或截图名" value="${esc(S.obsQuery)}"><button class="btn ghost small" type="submit">搜索</button></form>
        </div>
        <div class="table-wrap tall">
          <table class="data-table">
            <thead><tr><th>数据来源</th><th>测点</th><th>类型 / 区域</th><th>测的是什么</th><th>读数</th><th>单位</th><th>记录时间</th><th>数据说明</th><th>备注</th></tr></thead>
            <tbody>${rows || `<tr><td colspan="9"><div class="empty-state"><div class="empty-ico">数</div><b>没有找到符合条件的数据</b><p>换一个分类或搜索词再试试。</p></div></td></tr>`}</tbody>
          </table>
        </div>
        <div class="small-text muted mt-12">当前显示 ${S.obs.returned} / ${S.obs.total} 条。数据来自你上传截图的识图确认，仍需对照原图；项目没有预置业务数据。</div>
      </section>`;
  }

  /* ============================================================
   * Trend & comparison
   * ============================================================ */
  async function loadAnalytics() {
    const params = new URLSearchParams();
    if (S.analyticsPoint) params.set("point_id", S.analyticsPoint);
    if (S.analyticsDate) params.set("as_of", S.analyticsDate);
    S.analytics = await api(`/api/analytics?${params.toString()}`);
    if (!S.analytics.empty) {
      S.analyticsPoint = S.analytics.selected_point_id;
      S.analyticsDate = S.analytics.as_of;
    }
  }

  function renderTrendChart(sel, rule, pointResult, localMode = false) {
    const series = sel.series || [];
    const W = 780, H = 330, left = 52, right = 82, top = 22, bottom = 42;
    const pw = W - left - right, ph = H - top - bottom;
    const thresholds = rule.cumulative_thresholds_mm;
    const maxVal = Math.max(...series.map(p => p.value), ...Object.values(thresholds).map(Number));
    const yMax = Math.ceil((maxVal * 1.1) / 10) * 10;
    const x = i => series.length <= 1 ? left + pw / 2 : left + (i / (series.length - 1)) * pw;
    const y = v => top + (1 - v / yMax) * ph;
    const grid = [];
    for (let i = 0; i <= 5; i++) {
      const val = yMax * i / 5, yy = y(val);
      grid.push(`<line x1="${left}" y1="${yy}" x2="${left + pw}" y2="${yy}" stroke="#e8eff5" stroke-width="1"/><text x="${left - 10}" y="${yy + 4}" text-anchor="end" font-size="10.5" fill="#8091a4">${val}</text>`);
    }
    const thresholdLines = Object.entries(thresholds).map(([lv, val]) => {
      const yy = y(Number(val));
      return `<line x1="${left}" y1="${yy}" x2="${left + pw}" y2="${yy}" stroke="${LEVEL_COLORS[lv]}" stroke-width="1.25" stroke-dasharray="5 5" opacity=".75"/><text x="${left + pw + 8}" y="${yy + 3.5}" font-size="10.5" font-weight="600" fill="${LEVEL_COLORS[lv]}">${LEVEL_LABELS[lv]} ${val}</text>`;
    }).join("");
    const pts = series.map((p, i) => [x(i), y(p.value)]);
    const poly = pts.map(p => p.join(",")).join(" ");
    const area = `M ${pts[0][0]} ${top + ph} L ${poly.replaceAll(",", " ").split(" ").length ? pts.map(p => `${p[0]} ${p[1]}`).join(" L ") : ""} L ${pts[pts.length - 1][0]} ${top + ph} Z`;
    const step = Math.max(1, Math.ceil((series.length - 1) / 6));
    const tickIdx = [];
    for (let i = 0; i < series.length; i += step) tickIdx.push(i);
    if (tickIdx[tickIdx.length - 1] !== series.length - 1) tickIdx.push(series.length - 1);
    const xTicks = tickIdx.map(i => `<text x="${x(i)}" y="${top + ph + 22}" text-anchor="middle" font-size="10.5" fill="#7e90a2">${fmtDate(series[i].observed_at)}</text>`).join("");
    const color = LEVEL_COLORS[pointResult?.level || "none"];
    const dots = series.map((p, i) => {
      const isLatest = i === series.length - 1;
      return `<circle cx="${x(i)}" cy="${y(p.value)}" r="${isLatest ? 5.5 : 3.5}" fill="${isLatest && pointResult?.level !== "none" ? color : "#0f8d86"}" stroke="#fff" stroke-width="${isLatest ? 2.5 : 1.5}"><title>${esc(fmtTime(p.observed_at))} · ${num(p.value)} mm${p.rate !== null ? ` · 日增量 ${num(p.rate)} mm/d` : ""}</title></circle>`;
    }).join("");
    return `<div class="chart-wrap"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="累计位移趋势图">
      <defs><linearGradient id="area-teal" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="#14b8a6" stop-opacity=".2"/><stop offset="100%" stop-color="#14b8a6" stop-opacity=".015"/></linearGradient></defs>
      ${grid}${thresholdLines}
      <path d="${area}" fill="url(#area-teal)"/>
      <polyline points="${poly}" fill="none" stroke="#0f8d86" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round"/>
      ${dots}${xTicks}
      <text x="12" y="15" font-size="10" fill="#8091a4">单位：mm</text>
      <text x="${left + pw / 2}" y="${H - 3}" text-anchor="middle" font-size="10" fill="#8091a4">${localMode ? "观测日期（来自已确认识图读数）" : "观测日期（2026 年，每日 08:00）"}</text>
    </svg></div>`;
  }

  function renderLocalTrend(A) {
    const sel = A.selected, rule = A.active_rule;
    const pr = A.zone_results[sel.zone]?.points?.find(p => p.point_id === sel.point_id);
    const hasDelta = sel.n >= 2 && sel.last_delta !== null && sel.last_rate !== null;
    const direction = hasDelta ? (sel.last_delta > 0 ? "上升" : sel.last_delta < 0 ? "下降" : "持平") : "待补充";
    const pointOptions = A.point_options.map(p => `<option value="${esc(p.point_id)}" ${p.point_id === sel.point_id ? "selected" : ""}>${esc(p.point_name)} · ${esc(p.point_id)}</option>`).join("");
    const dateOptions = A.dates.map(d => `<option value="${esc(d)}" ${d === A.as_of ? "selected" : ""}>${esc(fmtTime(d))}${d === A.dates[A.dates.length - 1] ? "（最新确认）" : ""}</option>`).join("");
    const quality = sel.quality_issues || [];
    const triggers = (pr?.triggers || []).map(t => `<div class="trigger-line">触发原因：${esc(t.label === "最近一次日增量" ? "按读数间隔折算的日变化" : t.label)} <b>${num(t.value, 2)} ${esc(t.unit === "mm/d" ? "mm/天" : t.unit)}</b> 达到${esc(levelMeta(t.level).short)}预警线 ${esc(t.threshold)} ${esc(t.unit === "mm/d" ? "mm/天" : t.unit)}</div>`).join("");
    const issuesHtml = quality.map(q => `<div class="quality-issue"><b>读数提醒：</b>${esc(q.message)}</div>`).join("");
    const rows = A.comparison.rows.map(r => `<tr class="${r.point_id === sel.point_id ? "selected" : ""}">
      <td><span class="strong">${esc(r.point_id)}</span><br><span class="muted">${esc(r.point_name)}</span></td><td>${esc(r.sensor_type)}</td>
      <td class="num">${num(r.latest_value)}</td><td class="num">${r.last_delta === null ? "—" : `${r.last_delta > 0 ? "+" : ""}${num(r.last_delta)}`}</td>
      <td class="num">${r.last_rate === null ? "—" : `${r.last_rate > 0 ? "+" : ""}${num(r.last_rate)}`}</td><td class="num">${num(r.regression_rate_recent)}</td>
      <td>${r.quality_status === "ok" ? `<span class="pill teal">正常</span>` : `<span class="pill yellow">读数突跳</span>`}</td>
    </tr>`).join("");
    const needMore = hasDelta ? "" : `<div class="notice warn mt-16"><b>还需要至少两次不同时间的同测点读数：</b>${sel.point_id} 当前只有 ${sel.n} 次已确认累计位移读数。单次读数只能做阈值对照，暂时算不出变化量或速度。再上传同一测点另一个时间的截图并确认，曲线、变化量和速度就会自动出现。</div>`;
    return `
      ${howto("这一页怎么看", "这里的曲线和数字只来自你上传截图后人工确认的累计位移读数。选测点和时刻查看；同一测点要有至少两次不同时间的确认读数，才能计算变化量、变化速度和趋势。", "下一步：让 AI 分析", "decision")}
      <section class="panel panel-pad">
        <div class="flex between" style="align-items:flex-end"><div><h3 class="panel-title"><span class="bar"></span>已确认识图读数的变化</h3><div class="panel-sub">数据来源：识图确认 · 非预置、非教学仿真</div></div>
        <div class="analytics-controls"><div class="field"><label for="analytics-point">看哪个测点</label><select id="analytics-point">${pointOptions}</select></div><div class="field"><label for="analytics-date">看到哪个时刻</label><select id="analytics-date">${dateOptions}</select></div></div></div>
        <div class="notice info mt-16" style="font-size:11.5px">正在查看：<b>${esc(sel.point_name)}</b>（${esc(sel.point_id)}）· ${esc(sel.sensor_type)} · ${esc(sel.zone)}。共 ${sel.n} 次已确认累计位移读数；数值来自截图 OCR/视觉识别并经人工确认，仍需保留原图核对。</div>
      </section>
      <section class="metric-strip mt-16">
        <div class="metric-tile"><span>最新累计位移</span><b>${num(sel.latest_value)}<small>mm</small></b></div>
        <div class="metric-tile"><span>${hasDelta ? `比上次${direction}` : "比上次变化"}</span><b>${hasDelta ? `${sel.last_delta > 0 ? "+" : ""}${num(sel.last_delta)}` : "—"}<small>mm</small></b></div>
        <div class="metric-tile ${hasDelta && sel.last_rate > 0 ? "warn" : ""}"><span>最近一次间隔折算日变化</span><b>${hasDelta ? `${sel.last_rate > 0 ? "+" : ""}${num(sel.last_rate)}` : "—"}<small>mm/天</small></b></div>
        <div class="metric-tile"><span>近 4 次平均变化速度</span><b>${sel.regression_rate_recent === null ? "—" : `${sel.regression_rate_recent > 0 ? "+" : ""}${num(sel.regression_rate_recent)}`}<small>mm/天</small></b></div>
      </section>
      ${needMore}
      <div class="grid two mt-16">
        <section class="panel chart-panel">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>累计位移随时间的变化</h3><div class="panel-sub">${esc(sel.point_id)} · 共 ${sel.n} 次已确认记录 · ${esc(fmtTime(sel.start))} 至 ${esc(fmtTime(sel.end))}</div></div>${pr ? levelPill(pr.level, `单次/当前等级对照：${levelMeta(pr.level).label}`) : ""}</div>
          ${renderTrendChart(sel, rule, pr, true)}
          <div class="chart-legend"><span><i style="background:#0f8d86"></i>识图确认累计位移（mm）</span><span><i style="background:#3b82f6"></i>蓝色线 ${rule.cumulative_thresholds_mm.blue}</span><span><i style="background:#eab308"></i>黄色线 ${rule.cumulative_thresholds_mm.yellow}</span><span><i style="background:#f97316"></i>橙色线 ${rule.cumulative_thresholds_mm.orange}</span><span><i style="background:#ef4444"></i>红色线 ${rule.cumulative_thresholds_mm.red}</span></div>
        </section>
        <section class="panel panel-pad">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>自动计算与阈值对照</h3><div class="panel-sub">公式按相邻已确认读数的实际时间间隔计算，不靠模型心算</div></div></div>
          <div class="analysis-note">${hasDelta ? `截至 ${esc(fmtTime(sel.end))}，<b>${esc(sel.point_id)}</b> 最新确认累计位移为 <b>${num(sel.latest_value)} mm</b>，比上次${direction} <b>${num(Math.abs(sel.last_delta))} mm</b>；按两次读数的实际间隔折算，日均变化约 <b>${num(sel.last_rate)} mm/天</b>。` : `截至 ${esc(fmtTime(sel.end))}，<b>${esc(sel.point_id)}</b> 只有这 1 次已确认累计位移：<b>${num(sel.latest_value)} mm</b>。仅能按当前标准做单次阈值对照，不能计算变化速度或判断走势。`}</div>
          <div class="flex mt-12"><span class="pill gray">当前标准 ${esc(rule.version)}</span>${sel.quality_status === "ok" ? `<span class="pill teal">未发现突跳疑点</span>` : `<span class="pill yellow">有一次突跳疑点</span>`}</div>
          ${triggers}${issuesHtml}
          <div class="divider"></div><div class="small-text muted" style="line-height:1.95">
            · 「比上次变化」= 最新累计位移 − 上一时间点累计位移；同一次上传产生的不同测点是并列测点，不会互相相减。<br>
            · 「日均变化」= 相邻两次读数之差 ÷ 相隔天数；只有同一测点存在两个不同时间点时才计算。<br>
            · 当前判断只是按 ${esc(rule.version)} 规则和现有已确认读数做阈值/持续性对照；数据不足时不会虚构变化速度。
          </div>
        </section>
      </div>
      <section class="panel panel-pad mt-24">
        <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>已确认测点对照</h3><div class="panel-sub">同一时刻，把所有已确认测点的累计位移和可计算的变化放在一起看</div></div><span class="pill gray">${esc(fmtTime(A.as_of))}</span></div>
        <div class="table-wrap"><table class="data-table"><thead><tr><th>测点</th><th>数据类型</th><th>累计位移 mm</th><th>比上次变化 mm</th><th>最近间隔日均变化 mm/天</th><th>近4次平均 mm/天</th><th>读数检查</th></tr></thead><tbody>${rows}</tbody></table></div>
        <div class="small-text muted mt-12">浅绿色整行是当前选中的测点。所有数字均来自你人工确认的截图读数；采样时间间隔不固定，因此所有速度都按实际间隔折算。</div>
      </section>`;
  }

  function renderTrend() {
    if (!S.analytics) return `<div class="loading-panel"><div class="spinner"></div><span>正在计算变化趋势…</span></div>`;
    if (S.analytics.data_mode === "local_ocr") return renderLocalTrend(S.analytics);
    if (S.analytics.empty) {
      return `
        ${howto("这一页怎么用", "趋势图需要同一测点按时间排列的连续观测。项目没有预置教学仿真序列，当前也没有可绘制的连续数据。", "去上传截图", "interfaces")}
        <section class="panel"><div class="empty-state" style="padding:54px 22px"><div class="empty-ico">势</div><b>还没有可分析的趋势数据</b><p>项目预置的 4 张示例截图和教学仿真时序已移除。请先在「看懂界面」上传并确认你自己的监测截图读数；当前自动趋势图只面向连续监测序列，缺少数据时不会显示虚构曲线。</p><div class="flex" style="justify-content:center"><button class="btn primary small" data-action="navigate" data-page="interfaces">上传并识别截图 →</button><button class="btn ghost small" data-action="navigate" data-page="data">查看已确认数据</button></div></div></section>`;
    }
    const A = S.analytics, sel = A.selected, rule = A.active_rule, comp = A.comparison;
    const zr = A.zone_results[sel.zone];
    const pr = zr?.points?.find(p => p.point_id === sel.point_id);
    const pointOptions = A.point_options.map(p => `<option value="${esc(p.point_id)}" ${p.point_id === sel.point_id ? "selected" : ""}>${esc(p.point_name)} · ${esc(p.role)}</option>`).join("");
    const dateOptions = A.dates.map(d => `<option value="${esc(d)}" ${d === A.as_of ? "selected" : ""}>${esc(fmtTime(d))}${d === A.dates[A.dates.length - 1] ? "（最终时刻）" : d === "2026-12-09T08:00:00+08:00" ? "（跳变时刻）" : ""}</option>`).join("");
    const quality = sel.quality_issues || [];
    const issuesHtml = quality.map(q => `<div class="quality-issue"><b>⚠ ${esc(q.title)}：</b>${esc(q.message)}</div>`).join("");
    const triggers = (pr?.triggers || []).map(t => `<div class="trigger-line">触发原因：${esc(t.label === "最近一次日增量" ? "最近一天变化速度" : t.label)} <b>${num(t.value, 1)} ${esc(t.unit)}</b> 达到${esc(levelMeta(t.level).short)}预警线 ${esc(t.threshold)} ${esc(t.unit)}</div>`).join("");
    const rows = comp.rows.map(r => `<tr class="${r.point_id === sel.point_id ? "selected" : ""}">
      <td><span class="strong">${esc(r.point_id)}</span><br><span class="muted">${esc(r.point_name)}</span></td>
      <td>${esc(r.zone)}</td><td>${esc(r.sensor_type)}</td>
      <td class="num">${num(r.latest_value)}</td><td class="num">${r.last_delta > 0 ? "+" : ""}${num(r.last_delta)}</td><td class="num">${r.last_rate > 0 ? "+" : ""}${num(r.last_rate)}</td><td class="num">${num(r.regression_rate_recent)}</td>
      <td>${r.quality_status === "ok" ? `<span class="pill teal">正常</span>` : `<span class="pill yellow">读数突跳</span>`}</td>
    </tr>`).join("");
    const maxAbsRate = Math.max(1, ...comp.rows.map(r => Math.abs(r.last_rate || 0)));
    const bars = comp.rows.map(r => {
      const rate = r.last_rate || 0;
      const pct = Math.max(0, Math.min(100, Math.abs(rate) / maxAbsRate * 100));
      const cls = rate < 0 ? "subtle" : (r.point_id === sel.point_id ? "bad" : "");
      return `<div class="compare-bar-row"><span><b>${esc(r.point_id)}</b></span><div class="compare-bar-track"><div class="compare-bar-fill ${cls}" style="width:${pct}%"></div></div><span class="mono" style="text-align:right">${rate >= 0 ? "+" : ""}${num(rate)} mm/d</span></div>`;
    }).join("");
    const direction = sel.last_delta > 0 ? "上升" : sel.last_delta < 0 ? "下降" : "持平";
    return `
      ${howto("这一页怎么看", "先用右上角两个下拉框选「看哪个测点」和「看到哪一天」。左边看它的位移曲线，右边是自动算出的变化速度和判断依据；下方再和其他测点、稳定区域做比较。", "下一步：让 AI 分析", "decision")}
      <section class="panel panel-pad">
        <div class="flex between" style="align-items:flex-end">
          <div><h3 class="panel-title"><span class="bar"></span>看看位移怎么变化</h3><div class="panel-sub">先用右上角选测点和日期，再用下面的曲线、读数和对比找变化</div></div>
          <div class="analytics-controls">
            <div class="field"><label for="analytics-point">看哪个测点</label><select id="analytics-point">${pointOptions}</select></div>
            <div class="field"><label for="analytics-date">看到哪一天</label><select id="analytics-date">${dateOptions}</select></div>
          </div>
        </div>
        <div class="notice neutral mt-16" style="font-size:11.5px">正在查看：<b>${esc(sel.point_name)}</b> · ${esc(sel.sensor_type)} · ${esc(sel.zone)}。下面的数字是 <b>教学演示数据</b>，不是从论文截图里量出来的真实监测值。</div>
      </section>
      <section class="metric-strip mt-16">
        <div class="metric-tile"><span>最新累计位移</span><b>${num(sel.latest_value)}<small>mm</small></b></div>
        <div class="metric-tile"><span>比上次${direction}</span><b>${sel.last_delta > 0 ? "+" : ""}${num(sel.last_delta)}<small>mm</small></b></div>
        <div class="metric-tile ${sel.last_rate > 0 ? "warn" : ""}"><span>最近一天变化速度</span><b>${sel.last_rate > 0 ? "+" : ""}${num(sel.last_rate)}<small>mm/天</small></b></div>
        <div class="metric-tile"><span>近 4 次平均变化速度</span><b>${num(sel.regression_rate_recent)}<small>mm/天</small></b></div>
      </section>
      <div class="grid two">
        <section class="panel chart-panel">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>累计位移随时间的变化</h3><div class="panel-sub">${esc(sel.point_id)} · 共 ${sel.n} 次记录 · ${esc(fmtTime(sel.start))} 至 ${esc(fmtTime(sel.end))}</div></div>${pr ? levelPill(pr.level, `预警判断：${levelMeta(pr.level).label}`) : ""}</div>
          ${renderTrendChart(sel, rule, pr)}
          <div class="chart-legend"><span><i style="background:#0f8d86"></i>累计位移 · 教学演示（mm）</span><span><i style="background:#3b82f6"></i>蓝色预警线 ${rule.cumulative_thresholds_mm.blue}</span><span><i style="background:#eab308"></i>黄色预警线 ${rule.cumulative_thresholds_mm.yellow}</span><span><i style="background:#f97316"></i>橙色预警线 ${rule.cumulative_thresholds_mm.orange}</span><span><i style="background:#ef4444"></i>红色预警线 ${rule.cumulative_thresholds_mm.red}</span></div>
        </section>
        <section class="panel panel-pad">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>自动计算的结果</h3><div class="panel-sub">由公式算出，不靠 AI 猜；每个数字都能对上左侧曲线</div></div></div>
          <div class="analysis-note">
            截至 ${esc(fmtTime(A.as_of))}，<b>${esc(sel.point_id)}</b> 的累计位移是 <b>${num(sel.latest_value)} mm</b>，比上次${direction} <b>${num(Math.abs(sel.last_delta))} mm</b>，相当于最近一天移动 <b>${num(sel.last_rate)} mm</b>。
            把最近 4 次记录连起来看，平均每天变化约 <b>${num(sel.regression_rate_recent)} mm</b>，比前一次算出的速度快 ${sel.rate_change > 0 ? "+" : ""}${num(sel.rate_change)} mm/天。
          </div>
          <div class="flex mt-12">${pr ? levelPill(pr.level, `当前判断：${levelMeta(pr.level).label}`) : ""}<span class="pill gray">读数检查：${sel.quality_status === "ok" ? "没有发现突然跳动" : "有一次读数突然跳动"}</span>${pr && pr.raw_level !== pr.level ? `<span class="pill none">只看这次：${levelMeta(pr.raw_level).short} → 最终：${levelMeta(pr.level).short}</span>` : ""}</div>
          ${triggers}
          ${issuesHtml}
          <div class="divider"></div>
          <div class="sub-title">这些数是怎么来的</div>
          <div class="small-text muted" style="line-height:1.95">
            · 「最近一天变化速度」：最新读数减上次读数，再除以相隔天数；<br>
            · 「近 4 次平均变化速度」：把最近 4 次记录连成一条趋势线，看平均每天变多少，避免被一次波动带偏；<br>
            · ${pr ? (pr.raw_level !== pr.level ? `最新这一次读数达到${levelMeta(pr.raw_level).short}预警线，但新标准要求连续 ${pr.min_consecutive} 次都超标才提醒，目前只出现 ${pr.consecutive_counts?.[pr.raw_level] ?? 1} 次，所以最终判断为「${levelMeta(pr.level).label}」。` : `最终判断不只看一次读数：还要看当前标准是否要求“连续多次超标”或“多个传感器互相印证”。`) : ""}
          </div>
        </section>
      </div>
      <div class="grid two mt-24">
        <section class="panel panel-pad">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>和其他测点比一比</h3><div class="panel-sub">同一时刻，把每个测点的累计位移、最近变化和变化速度放在一起看</div></div><span class="pill gray">${esc(fmtTime(A.as_of))}</span></div>
          <div class="table-wrap"><table class="data-table"><thead><tr><th>测点</th><th>所在区域</th><th>设备类型</th><th>累计位移 mm</th><th>比上次变化 mm</th><th>最近一天变化 mm</th><th>近4次平均变化 mm/天</th><th>读数检查</th></tr></thead><tbody>${rows}</tbody></table></div>
          <div class="small-text muted mt-12">浅绿色整行是当前选中的测点。所有数字来自同一套教学演示数据；切回上面改日期，可以看到不同时间的判断。</div>
        </section>
        <section class="panel panel-pad">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>异常区域和稳定区域比一比</h3><div class="panel-sub">除了“和上次比”，再看看目标区域是否比正常区域变化更快</div></div></div>
          <div class="grid two-even" style="gap:10px">
            <div class="metric-tile"><span>${esc(comp.target_zone)} · 平均一天变化</span><b>${comp.target_mean_rate >= 0 ? "+" : ""}${num(comp.target_mean_rate)}<small>mm/天</small></b></div>
            <div class="metric-tile"><span>${esc(comp.control_zone)} · 平均一天变化</span><b>${comp.control_mean_rate >= 0 ? "+" : ""}${num(comp.control_mean_rate)}<small>mm/天</small></b></div>
          </div>
          <div class="mt-16">${bars}</div>
          <div class="analysis-note mt-12">目标区最近一天平均变化 <b>${comp.target_mean_rate >= 0 ? "+" : ""}${num(comp.target_mean_rate)} mm</b>，稳定对照区为 <b>${comp.control_mean_rate >= 0 ? "+" : ""}${num(comp.control_mean_rate)} mm</b>，两者相差 <b>${comp.rate_difference >= 0 ? "+" : ""}${num(comp.rate_difference)} mm/天</b>。这只是数值对比，是否给出提醒仍要看预警标准。</div>
          <div class="notice info mt-12" style="font-size:11.5px">系统不会只看平均值：一个测点突然跳高会把平均值拉大，但这不代表整片坡面都危险；最终还要逐个测点检查，并看其他传感器是否也异常。</div>
        </section>
      </div>`;
  }

  /* ============================================================
   * Decision console
   * ============================================================ */
  const SCENARIOS = {
    multi: { title: "情况一：真的在变危险", tag: "应当提醒", tagCls: "alert", desc: "东帮 GNSS-01 的位移越来越快，同一片坡面的深部测斜 INC-01 也出现异常。", expected: "AI 应给出橙色提醒", as_of: () => S.config.final_as_of, zone: () => "东帮示范坡面" },
    spike: { title: "情况二：一次异常读数", tag: "容易误报", tagCls: "", desc: "GNSS-03 有一次读数突然升高又恢复，其他设备没有异常。", expected: "先别慌，应提示检查读数", as_of: () => "2026-12-09T08:00:00+08:00", zone: () => "东帮示范坡面" },
    stable: { title: "情况三：正常对照", tag: "不应提醒", tagCls: "", desc: "北帮稳定测点只有小幅波动，一切正常。", expected: "AI 应说一切正常", as_of: () => S.config.final_as_of, zone: () => "北帮稳定基准区" },
  };

  async function runAgent() {
    S.busy = "run-agent";
    S.justProposed = null;
    render();
    try {
      const res = await api("/api/runs", { method: "POST", body: { as_of: S.decisionForm.as_of, zone: S.decisionForm.zone, goal: `看看 ${fmtTime(S.decisionForm.as_of)} 的${S.decisionForm.zone}有没有风险，并给出处理建议` } });
      S.currentRun = res.run;
      setFeedbackDefaults(res.run);
      await refreshCore();
      toast("分析完成：右边就是结论、依据和建议。", "success");
    } catch (err) { toast(err.message, "error"); }
    finally { S.busy = null; render(); }
  }

  function setFeedbackDefaults(run) {
    const issues = run?.result?.data_quality_issues || [];
    if (issues.length && run?.risk_level !== "orange" && run?.risk_level !== "red") {
      S.feedback = { outcome: "false_positive", cause: "一次读数突然升高，疑似传感器或通信抖动；下一次记录恢复正常。", comment: "现场没有异常，其他传感器也不支持这个判断。" };
    } else {
      S.feedback = { outcome: "confirmed", cause: "现场复核确认异常属实，已按预案加强巡查。", comment: "多个传感器的证据互相吻合，提醒有效。" };
    }
  }

  async function openRun(id) {
    try {
      S.currentRun = await api(`/api/runs/${id}`);
      S.justProposed = null;
      if (S.currentRun.work_order?.status === "awaiting_feedback") setFeedbackDefaults(S.currentRun);
      S.decisionForm = { as_of: S.currentRun.as_of || S.decisionForm.as_of, zone: S.currentRun.zone || S.decisionForm.zone };
      S.scenario = "custom";
      if (S.page !== "decision") { S.page = "decision"; render(); window.scrollTo({ top: 0, behavior: "smooth" }); }
      else render();
    } catch (err) { toast(err.message, "error"); }
  }

  function renderLocalDecisionView(cfg) {
    const busy = S.busy === "run-agent";
    const dates = cfg.dates || [], zones = cfg.zones || [];
    const dateOptions = dates.map(d => `<option value="${esc(d)}" ${d === S.decisionForm.as_of ? "selected" : ""}>${esc(fmtTime(d))}${d === dates[dates.length - 1] ? "（最新确认）" : ""}</option>`).join("");
    const zoneOptions = zones.map(z => `<option value="${esc(z)}" ${z === S.decisionForm.zone ? "selected" : ""}>${esc(z)}</option>`).join("");
    const launch = `
      <section class="panel">
        <div class="agent-launch">
          <div>
            <div class="hero-kicker" style="color:#0d9488">使用你已确认的读数 · 规则透明 · 最后由你决定</div>
            <h2>用已确认的截图读数分析一次：有没有风险？该怎么办？</h2>
            <p>不再依赖预置演示数据。系统会读取你在「看懂界面」上传并人工确认的累计位移读数，按实际时间间隔计算变化、套用当前预警标准，再给出判断依据和建议。只有单次读数时只能做阈值对照；数据不足的地方会明确提示。</p>
            <div class="run-controls mt-12">
              <div class="field"><label for="decision-date">分析到哪个时刻</label><select id="decision-date">${dateOptions}</select></div>
              <div class="field"><label for="decision-zone">分析范围</label><select id="decision-zone">${zoneOptions}</select></div>
              <button class="btn primary" data-action="run-agent" ${busy ? "disabled" : ""}>${busy ? `<span class="spinner"></span> 正在分析…` : "开始分析 →"}</button>
            </div>
            <div class="notice info mt-16" style="font-size:11.5px"><b>数据来源：</b>识图确认的累计位移读数（${cfg.points.length} 个测点，${dates.length} 个确认时刻）。变化速度只在同一测点存在两次或以上不同时间读数时计算；全部速度按实际间隔折算。阈值初筛不替代专业连续监测。</div>
          </div>
        </div>
      </section>`;
    const placeholder = `<section class="panel mt-24"><div class="empty-state" style="padding:38px 20px"><div class="empty-ico">判</div><b>还没有运行分析</b><p>选好时刻后点击上方「开始分析」，系统会保存一条可回看的分析记录，告诉你每个已确认测点的累计位移、可计算的变化速度以及是否达到预警线。</p></div></section>`;
    return `${howto("这一页怎么看", "这里使用你上传截图后人工确认的累计位移读数。选择确认时刻和范围，点「开始分析」；结果完全基于已确认读数与当前预警标准，不会引用已删除的教学仿真数据。", "先去看趋势", "trend")}${launch}${S.currentRun ? renderRunConsole(S.currentRun) : placeholder}`;
  }

  function renderDecision() {
    const cfg = S.config;
    if (cfg?.data_mode === "local_ocr") return renderLocalDecisionView(cfg);
    if (!S.currentRun && !(cfg?.points || []).length) {
      return `
        ${howto("这一页怎么用", "风险研判需要多期、连续的监测数据做趋势计算和质量检查。空白项目不会用示例数据假装分析。", "去上传截图", "interfaces")}
        <section class="panel"><div class="empty-state" style="padding:54px 22px"><div class="empty-ico">判</div><b>还没有可运行风险分析的连续数据</b><p>预置的 4 张示例截图、截图读数与教学仿真时序已经移除。当前没有连续监测序列，所以不会生成风险结论、等级或处理建议。请先上传并确认你自己的监测读数。</p><div class="flex" style="justify-content:center"><button class="btn primary small" data-action="navigate" data-page="interfaces">上传并识别截图 →</button><button class="btn ghost small" data-action="navigate" data-page="chat">问 AI 助手怎么用</button></div></div></section>`;
    }
    const isBusy = S.busy === "run-agent";
    const scenarioCards = Object.entries(SCENARIOS).map(([key, sc]) => `<button class="scenario ${S.scenario === key ? "active" : ""}" data-action="scenario" data-scenario="${key}">
      <div class="sc-top"><b>${esc(sc.title)}</b><span class="sc-expected ${sc.tagCls}">${esc(sc.tag)}</span></div><small>${esc(sc.desc)}<br><span style="color:#7d8fa2">预期：${esc(sc.expected)}</span></small></button>`).join("");
    const zoneOptions = cfg.zones.map(z => `<option value="${esc(z)}" ${z === S.decisionForm.zone ? "selected" : ""}>${esc(z)}</option>`).join("");
    const dateOptions = cfg.dates.map(d => `<option value="${esc(d)}" ${d === S.decisionForm.as_of ? "selected" : ""}>${esc(fmtTime(d))}${d === cfg.final_as_of ? " · 最终时刻" : d === "2026-12-09T08:00:00+08:00" ? " · 跳变时刻" : ""}</option>`).join("");
    const launch = `
      <section class="panel">
        <div class="agent-launch">
          <div>
            <div class="hero-kicker" style="color:#0d9488">会查数据 · 会算变化 · 会讲依据 · 最后由你决定</div>
            <h2>让 AI 帮你分析一次：有没有风险？该怎么办？</h2>
            <p>不用懂算法。先选下面的情况，再点「开始分析」，AI 会自己查各个测点、比较变化、套用预警标准，然后告诉你结论、原因和建议。是否采纳，由你决定。</p>
            <div class="scenario-grid">${scenarioCards}</div>
            <div class="run-controls mt-12">
              <div class="field"><label for="decision-zone">分析哪个区域</label><select id="decision-zone">${zoneOptions}</select></div>
              <div class="field" style="min-width:230px"><label for="decision-date">看到哪一天</label><select id="decision-date">${dateOptions}</select></div>
              <span class="pill ${S.scenario === "custom" ? "gray" : "teal"}">${S.scenario === "custom" ? "自定义参数" : "预设场景"}</span>
            </div>
          </div>
          <div><button class="btn primary large" data-action="run-agent" ${isBusy ? "disabled" : ""}>${isBusy ? `<span class="spinner"></span> AI 正在分析…` : "开始分析 →"}</button></div>
        </div>
      </section>`;
    if (!S.currentRun) {
      return launch + `<section class="panel mt-24"><div class="empty-state" style="padding:48px 20px"><div class="empty-ico">判</div><b>还没有分析结果，点上面的「开始分析」试试</b><p>第一次建议直接用「情况一：真的在变危险」，看 AI 怎样给出橙色提醒和依据。看完后可以再试「情况二：一次异常读数」，故意反馈一次误报，看看系统怎样改进预警标准。</p><div class="flex" style="justify-content:center"><span class="pill teal">AI 查数据</span><span class="muted">→</span><span class="pill blue">算变化</span><span class="muted">→</span><span class="pill blue">比各点</span><span class="muted">→</span><span class="pill orange">给结论</span><span class="muted">→</span><span class="pill gray">你来决定</span></div></div></section>`;
    }
    return launch + renderRunConsole(S.currentRun);
  }

  function describeTrace(step) {
    const o = step.output || {};
    switch (step.tool) {
      case "load_monitoring_context": return `本次采用预警标准 ${o.rule_version}，读取 ${o.series_count} 个测点的记录，其中目标区域 ${o.zone_series_count} 个。`;
      case "analyze_trend": return `给 ${o.features?.length || 0} 个测点算出「一共移动多少、最近一天变化多快」，并检查有没有读数突然跳动。`;
      case "compare_multisource": return `目标区最近一天平均变化 ${num(o.target_mean_rate)} mm，稳定对照区 ${num(o.control_mean_rate)} mm，相差 ${num(o.rate_difference)} mm；同时比较同一区域的地表与深部测点。`;
      case "assess_risk_by_rules": return `按预警标准 ${step.input?.rule_version} 逐项核对，最终判断为：${levelMeta(o.level).label}。`;
      case "huawei_maas_explain": return o.error ? "云端 AI 解释暂不可用，已改用系统固定说明；数值和结论不受影响。" : "由华为云 AI 把已经算好的结论解释成容易读懂的话，不修改数字和结论。";
      case "approve_and_dispatch": return `你点同意后生成工单 ${o.work_order_code}，并模拟发送：${(o.channels || []).join("、")}。`;
      case "record_human_feedback": return `你提交的反馈是「${o.outcome_label}」；原因：${o.cause || "未填写"}。`;
      case "approve_and_activate_rule": return `你同意启用新标准：${o.old_version} → ${o.new_version}；回放里的误报从 ${o.backtest_before?.fp} 次变成 ${o.backtest_after?.fp} 次。`;
      default: return step.title || "";
    }
  }

  const TRACE_TITLES = {
    load_monitoring_context: "读取这次要分析的数据",
    analyze_trend: "算出位移变化，检查有没有异常读数",
    compare_multisource: "和其他测点、稳定区域做比较",
    assess_risk_by_rules: "按预警标准给出判断",
    huawei_maas_explain: "把结论解释成容易读懂的话",
    approve_and_dispatch: "你同意后生成工单并模拟派单",
    record_human_feedback: "记录你反馈的处理结果",
    approve_and_activate_rule: "你同意后启用新的预警标准",
  };

  function renderRunConsole(run) {
    const R = run.result, zr = R.zone_result, level = run.risk_level || zr.level;
    const localRun = R.source_kind === "local_image_ocr";
    const meta = levelMeta(level);
    const pointRows = zr.points.map(p => {
      const triggers = (p.triggers || []).map(t => `<div class="trigger-line">✓ ${esc(t.label === "最近一次日增量" ? "最近一天变化速度" : t.label)} <b>${num(t.value, 1)} ${esc(t.unit === "mm/d" ? "mm/天" : t.unit)}</b> 达到${esc(levelMeta(t.level).short)}预警线 ${esc(t.threshold)} ${esc(t.unit === "mm/d" ? "mm/天" : t.unit)}</div>`).join("");
      let transition = "";
      if (p.downgraded_reasons?.length) {
        transition = `<div class="point-downgrade">这次读数达到 <b>${esc(levelMeta(p.raw_level).short)}</b> 预警线，但同区域还没有其他类型的传感器同时异常。新标准要求橙色/红色提醒需要多个传感器互相印证，所以暂按 <b>${esc(levelMeta(p.level).label)}</b> 处理。</div>`;
      } else if (p.raw_level !== p.level) {
        const count = p.consecutive_counts?.[p.raw_level] ?? 0;
        transition = `<div class="point-downgrade">这一次读数达到 <b>${esc(levelMeta(p.raw_level).short)}</b> 预警线，但新标准要求连续 <b>${p.min_consecutive ?? 1} 次</b>都超标才提醒，最近只有 <b>${count}/${p.min_consecutive ?? 1}</b> 次，所以最终判断为 <b>${esc(levelMeta(p.level).label)}</b>。这条读数仍被标记为“可能只是突然跳动”，建议先检查设备并复测。</div>`;
      }
      const corr = p.corroborated_by?.length ? `<span class="pill green">多个传感器都异常：${esc(p.corroborated_by.join("、"))}</span>` : "";
      const rawPill = p.raw_level !== p.level ? `<span class="pill gray">单次读数：${esc(levelMeta(p.raw_level).short)}</span>` : "";
      return `<div class="point-row ${p.level === level && level !== "none" ? "top" : ""}">
        <div class="point-row-head"><div><b>${esc(p.point_name)}</b><small>${esc(p.point_id)} · ${esc(p.sensor_type)}</small></div><div class="flex">${rawPill}${levelPill(p.level, `最终判断：${levelMeta(p.level).label}`)}${corr}</div></div>
        <div class="point-metrics"><span>累计位移 <b>${num(p.latest_value)} mm</b></span><span>比上次 <b>${p.last_delta > 0 ? "+" : ""}${num(p.last_delta)} mm</b></span><span>最近一天 <b>${p.last_rate > 0 ? "+" : ""}${num(p.last_rate)} mm/天</b></span><span>近4次平均 <b>${num(p.regression_rate_recent)} mm/天</b></span>${p.quality_status !== "ok" ? '<span class="pill yellow">读数可能有问题</span>' : ""}</div>
        ${triggers}${transition}
      </div>`;
    }).join("");
    const issues = R.data_quality_issues || [];
    const issuesHtml = issues.map(i => `<div class="quality-issue"><b>读数提醒：</b>${esc(i.message)}</div>`).join("");
    const recos = (R.recommendations || []).map(x => `<li>${esc(x)}</li>`).join("");
    const trace = run.trace.map((step, i) => `<div class="trace-item"><span class="trace-dot"></span><div class="trace-head"><span class="phase-tag ${esc(step.phase)}">${esc(step.phase)}</span><b>${esc(TRACE_TITLES[step.tool] || step.title)}</b>${step.elapsed_ms !== undefined ? `<span class="muted" style="font-size:10px">${esc(step.elapsed_ms)} ms</span>` : ""}</div><div class="trace-desc">${esc(describeTrace(step))}</div><details class="json-details"><summary>查看这一步的原始记录（给技术人员看）</summary><pre class="json">${esc(JSON.stringify({ input: step.input, output: step.output }, null, 2))}</pre></details></div>`).join("");
    let actionHtml = "";
    if (run.work_order) {
      actionHtml = renderWorkOrder(run.work_order, true);
    } else if (run.status === "awaiting_approval" && ["blue", "yellow", "orange", "red"].includes(level)) {
      const busy = S.busy === "approve";
      actionHtml = `<div class="action-box"><h4>要采纳这个建议吗？由你决定</h4><p>AI 只提出建议，不会自动发通知。点下面的按钮表示你同意处理：系统会生成一张工单，并模拟发送给值班、地测和巡查人员（不会真的联系任何人，也不会控制设备）。</p><div class="flex mt-12"><button class="btn warn" data-action="approve-run" data-id="${run.id}" ${busy ? "disabled" : ""}>${busy ? `<span class="spinner"></span> 正在生成工单…` : "同意并生成处理工单 →"}</button><span class="pill gray">模拟批准人：值班负责人</span></div></div>`;
    } else if (run.status === "data_quality_review") {
      actionHtml = `<div class="action-box"><h4>先别发布预警：先检查设备，再复测一次</h4><p>这次只是某个测点的一次读数突然升高，没有连续出现，其他传感器也没有异常。最终判断是「未到预警线」，但保留了一条读数提醒：请检查传感器、供电和通信，看看下一次读数是否恢复正常。</p></div>`;
    } else if (run.status === "monitoring") {
      actionHtml = `<div class="action-box"><h4>暂时不用处理，继续观察</h4><p>这次没有测点达到需要提醒的程度，系统已保存本次分析记录。过一段时间再看一眼即可。</p></div>`;
    }
    if (S.justProposed && S.justProposed.trigger_run_id === run.id) {
      actionHtml += `<div class="notice ok mt-16"><b>你的反馈已收到。</b>系统据此生成了预警标准的改进建议 ${esc(S.justProposed.proposal_code)}，并用同一批历史案例做了回测。 <button class="btn primary small" data-action="goto-proposal" data-id="${S.justProposed.id}" style="margin-left:7px">看看改了什么、效果如何 →</button></div>`;
    }
    return `
      <section class="panel console mt-24">
        <div class="console-head">
          <div><h3>AI 的分析结果 <span class="pill gray" style="margin-left:5px">第 #${run.id} 次分析</span></h3><small>${esc(run.goal || "")}</small></div>
          <div class="flex">${statusPill(run.status)}<span class="pill gray">采用标准 ${esc(R.rule_version || run.rule_version || "—")}</span></div>
        </div>
        <div class="console-body">
          <div class="risk-card ${esc(level)}">
            <div class="risk-kicker">系统按预警标准给出的判断</div>
            <div class="risk-title-row"><h2>${esc(zr.zone)} · ${esc(meta.label)}</h2><span class="risk-stamp">${localRun ? "识图确认读数 · 仅供辅助" : "课堂演示 · 请勿用于真实预警"}</span></div>
            <p class="risk-summary">${esc(R.summary)}</p>
            <div class="risk-meta"><span>分析时间<b>${esc(fmtTime(R.as_of || run.as_of))}</b></span><span>采用标准<b>${esc(R.rule_version || run.rule_version)}</b></span><span>说明生成<b>${esc((R.explanation_source || "").includes("华为云") ? "华为云 AI" : "系统自动生成")}</b></span><span>数据类型<b>${localRun ? "人工确认识图读数" : "教学演示数据"}</b></span></div>
          </div>
          ${issuesHtml}
          <div class="decision-grid">
            <div><div class="sub-title" style="margin-top:2px">为什么这样判断？看看同区域 ${zr.points.length} 个测点</div><div class="point-evidence">${pointRows}</div></div>
            <div>
              <div class="sub-title" style="margin-top:2px">建议怎么处理？最后由人来决定</div>
              <div class="analysis-note" style="background:#fff;border-color:var(--line)"><ol class="reco-list">${recos}</ol></div>
              <div class="notice neutral mt-12" style="font-size:11px">${esc(R.disclaimer || "教学演示参数，非安全生产依据。")}</div>
            </div>
          </div>
          ${actionHtml}
        </div>
        <div class="console-body" style="border-top:1px solid var(--line);background:#fcfefe">
          <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>AI 是怎么一步步分析的</h3><div class="panel-sub">共 ${run.trace.length} 步，每一步都留有记录 · AI 负责解释，数字由公式算出，预警按标准判断</div></div><span class="pill gray">${(R.explanation_source || "").includes("华为云") ? "华为云 AI 解释" : "系统自动说明"}</span></div>
          <div class="trace-list">${trace}</div>
        </div>
      </section>`;
  }

  function renderWorkOrder(wo, showFeedbackForm = true) {
    const actions = (wo.actions || []).map(a => `<div class="dispatch-item"><div><b>${esc(a.channel)}</b><small>${esc(fmtTime(a.at))} · ${a.simulated ? "模拟发送" : "已发送"}</small></div><div><span class="strong" style="color:#2d526b">→ ${esc(a.target)}</span><p>${esc(a.content)}</p></div></div>`).join("");
    const feedbacks = (wo.feedback || []).map(f => `<div class="notice ${["false_positive", "sensor_fault"].includes(f.outcome) ? "warn" : "ok"} mt-12"><b>你的反馈：${esc(OUTCOME_LABEL[f.outcome] || f.outcome)}</b> · ${esc(f.actor || "值班负责人")} · ${esc(fmtTime(f.created_at))}<br>原因：${esc(f.cause || "未填写")}${f.comment ? `<br>备注：${esc(f.comment)}` : ""}</div>`).join("");
    let form = "";
    if (showFeedbackForm && wo.status === "awaiting_feedback" && !(wo.feedback || []).length) {
      const busy = S.busy === "feedback";
      const outcomes = S.config?.outcomes || {};
      const radios = Object.entries(outcomes).map(([val, info]) => `<label class="radio-card"><input type="radio" name="feedback-outcome" value="${esc(val)}" ${S.feedback.outcome === val ? "checked" : ""}><span><b>${esc(info.short)}</b><br><span class="muted">${esc(info.label)}</span></span></label>`).join("");
      form = `<form id="feedback-form" data-id="${wo.id}" class="mt-16">
        <div class="sub-title">请告诉我们：这次提醒准不准？</div>
        <div class="radio-grid">${radios}</div>
        <div class="form-grid">
          <div class="field"><label for="feedback-cause">为什么这样判断？</label><input id="feedback-cause" type="text" value="${esc(S.feedback.cause)}" placeholder="例如：一次读数突然升高，疑似传感器抖动"></div>
          <div class="field"><label for="feedback-comment">其他备注</label><input id="feedback-comment" type="text" value="${esc(S.feedback.comment)}" placeholder="现场核实情况、后续措施等"></div>
        </div>
        <div class="flex mt-12"><button class="btn primary" type="submit" ${busy ? "disabled" : ""}>${busy ? `<span class="spinner"></span> 正在处理反馈…` : "提交反馈，看看怎样改进"}</button><span class="small-text muted">选「误报」或「设备异常」，系统会提出改进预警标准的建议；是否采用由你决定。选「确认有效」则保持原标准。</span></div>
      </form>`;
    }
    const statusCls = wo.status === "awaiting_feedback" ? "orange" : "green";
    const statusText = wo.status === "awaiting_feedback" ? "处理中 · 等你反馈" : "已处理完成";
    return `<div class="workorder-card">
      <div class="workorder-head"><div><span class="workorder-code">${esc(wo.code)}</span><b>${esc(wo.title)}</b></div><div class="flex">${levelPill(wo.risk_level)}<span class="pill ${statusCls}">${statusText}</span></div></div>
      <div class="workorder-body">
        <div class="flex between"><div class="sub-title">处理记录 · 批准人 ${esc(wo.created_by || "值班负责人")} · ${esc(fmtTime(wo.approved_at || wo.created_at))}</div><span class="pill gray">以下通知均为教学模拟</span></div>
        <div class="dispatch-list">${actions}</div>
        ${feedbacks}${form}
      </div>
    </div>`;
  }

  async function approveCurrentRun() {
    const run = S.currentRun;
    S.busy = "approve";
    render();
    try {
      await api(`/api/runs/${run.id}/approve-execute`, { method: "POST", body: { actor: "演示值班负责人" } });
      S.currentRun = await api(`/api/runs/${run.id}`);
      setFeedbackDefaults(S.currentRun);
      await refreshCore();
      toast("已生成处理工单；接下来的通知都是课堂模拟，不会真的发出去。", "success");
    } catch (err) { toast(err.message, "error"); }
    finally { S.busy = null; render(); }
  }

  async function submitFeedback(form) {
    const woId = Number(form.dataset.id);
    S.busy = "feedback";
    // 提交前从表单兜底同步一次，避免浏览器自动填充或输入事件遗漏。
    const checked = form.querySelector('input[name="feedback-outcome"]:checked');
    if (checked) S.feedback.outcome = checked.value;
    const causeEl = $("#feedback-cause", form), commentEl = $("#feedback-comment", form);
    if (causeEl) S.feedback.cause = causeEl.value;
    if (commentEl) S.feedback.comment = commentEl.value;
    render();
    try {
      const res = await api(`/api/work-orders/${woId}/feedback`, { method: "POST", body: S.feedback });
      const runId = S.currentRun.id;
      S.currentRun = await api(`/api/runs/${runId}`);
      await refreshCore();
      if (res.proposal) {
        S.justProposed = { id: res.proposal.id, proposal_code: res.proposal.proposal_code, trigger_run_id: runId };
        toast("已收到反馈。系统据此生成了一条改进预警标准的建议，等你确认。", "success");
      } else {
        S.justProposed = null;
        toast(res.feedback?.outcome === "confirmed" ? "已记录：这次提醒有效，预警标准保持不变。" : "反馈已记录。", "success");
      }
    } catch (err) { toast(err.message, "error"); }
    finally { S.busy = null; render(); }
  }

  /* ============================================================
   * Work orders & optimization
   * ============================================================ */
  async function loadWork() {
    const [props, orders, rdata] = await Promise.all([api("/api/proposals"), api("/api/work-orders"), api("/api/rules")]);
    S.work = { proposals: props.items, orders: orders.items, rules: rdata };
  }

  function ruleSummaryBlock(rule) {
    const cum = rule.cumulative_thresholds_mm || {}, rate = rule.rate_thresholds_mm_per_day || {};
    return `<table class="rule-mini-table"><thead><tr><th></th><th style="color:#3b82f6">蓝色提醒</th><th style="color:#a16207">黄色提醒</th><th style="color:#c2410c">橙色提醒</th><th style="color:#b91c1c">红色提醒</th></tr></thead><tbody>
      <tr><th>累计位移 mm</th><td class="blue">${cum.blue}</td><td class="yellow">${cum.yellow}</td><td class="orange">${cum.orange}</td><td class="red">${cum.red}</td></tr>
      <tr><th>一天变化 mm</th><td class="blue">${rate.blue}</td><td class="yellow">${rate.yellow}</td><td class="orange">${rate.orange}</td><td class="red">${rate.red}</td></tr>
    </tbody></table>`;
  }

  function evalBadge(level, note = "") {
    const label = { none: "正常，不提醒", blue: "蓝色提醒", yellow: "黄色提醒", orange: "橙色提醒", red: "红色提醒" }[level || "none"] || level;
    return `<span class="pill ${esc(level || "none")}">${esc(label)}</span>${note ? `<br><span class="muted" style="font-size:10.5px">${esc(note)}</span>` : ""}`;
  }

  function renderProposal(p) {
    const m = p.metrics, b = m.baseline, c = m.candidate;
    const scenarioNames = { stable_control: "情况三 · 正常对照", multi_source_anomaly: "情况一 · 真的在变危险", single_sensor_spike: "情况二 · 一次异常读数" };
    const details = c.details.map(row => {
      const baseRow = b.details.find(x => x.id === row.id) || {};
      const baseNote = baseRow.predicted_level === "none" && baseRow.predicted_data_quality_issue ? "无危险，但有读数提醒" : "";
      const candNote = row.predicted_data_quality_issue ? "不提醒，但建议检查读数" : "";
      return `<tr><td><b>${esc(scenarioNames[row.id] || row.title)}</b><br><span class="muted" style="font-weight:400">${esc(fmtTime(row.as_of))} · ${esc(row.zone)}</span></td><td>${row.expected_hazard ? `<span class="pill orange">应该提醒</span>` : `<span class="pill teal">不应该提醒</span>`}</td>
        <td>${evalBadge(baseRow.predicted_level || "none", baseNote)}<br><span class="${baseRow.correct ? "better" : "worse"}" style="font-size:11px">${baseRow.correct ? "✓ 判断正确" : "✗ 这次误报了"}</span></td>
        <td>${evalBadge(row.predicted_level || "none", candNote)}<br><span class="${row.correct ? "better" : "worse"}" style="font-size:11px">${row.correct ? "✓ 判断正确" : "✗ 这次误报了"}</span></td>
        <td>${row.predicted_data_quality_issue ? `<span class="pill yellow">保留读数提醒</span><br><span class="muted" style="font-size:10.5px">不发布危险提醒，建议检查设备并复测</span>` : `<span class="muted">没有异常读数</span>`}</td></tr>`;
    }).join("");
    const statusPillHtml = p.status === "proposed" ? `<span class="pill orange">等你确认</span>` : p.status === "approved" ? `<span class="pill green">已同意启用</span>` : `<span class="pill red">暂不采用</span>`;
    let buttons = "";
    if (p.status === "proposed") {
      const busy = S.busy === `proposal-${p.id}`;
      buttons = `<div class="flex mt-16"><button class="btn primary" data-action="approve-proposal" data-id="${p.id}" ${busy ? "disabled" : ""}>${busy ? `<span class="spinner"></span> 启用中…` : `同意启用 ${esc(p.candidate_version)} →`}</button><button class="btn danger-ghost" data-action="reject-proposal" data-id="${p.id}" ${busy ? "disabled" : ""}>暂不采用</button><span class="small-text muted">同意后新标准立刻生效，旧版会保留下来，随时能查。</span></div>`;
    } else if (p.status === "approved") {
      buttons = `<div class="notice ok mt-16"><b>已同意启用：</b>${esc(p.candidate_version)} 从 ${esc(fmtTime(p.decided_at))} 起生效，确认人 ${esc(p.decided_by || "指导教师")}。 <button class="btn primary small" data-action="rerun-trend" style="margin-left:7px">到趋势页看看 ${esc(p.candidate_version)} 的判断 →</button></div>`;
    }
    return `<section class="panel proposal-card" id="proposal-${p.id}" ${S.highlightProposal === p.id ? 'style="box-shadow:0 0 0 3px rgba(20,184,166,.19), var(--shadow)"' : ""}>
      <div class="proposal-head"><div><h3>预警标准改进建议 <span class="mono" style="font-size:13px;color:#0f766e">${esc(p.proposal_code)}</span></h3><small>来自你的一次误报反馈 · 旧标准 ${esc(p.base_version)} → 改进版 ${esc(p.candidate_version)} · ${esc(fmtTime(p.created_at))}</small></div>${statusPillHtml}</div>
      <div class="proposal-body">
        <div class="sub-title">为什么要改？</div><p class="proposal-rationale">你反馈了“误报”：旧标准看到一次读数超过预警线就提醒，容易被一次突然跳动带偏。下面的改进版<b>不提高任何数值门槛</b>，而是增加两个更谨慎的条件，让提醒更可信。</p>
        <div class="sub-title mt-16">改了什么？</div>
        <div class="diff-list">${(p.changes || []).map(ch => `<div class="diff-item"><b>${ch.field === "persistence" ? "① 要连续超标才提醒" : "② 要多个传感器互相印证"}</b>${ch.field === "persistence" ? `同一测点要连续 ${esc(p.rules.persistence?.min_consecutive ?? 2)} 次记录都达到某条预警线，才给出该等级提醒。偶尔一次不算。` : "橙色或红色提醒，除了这个测点超标，还要求同区域另一种类型的传感器也达到黄色提醒或更高。"}</div>`).join("") || `<div class="diff-item">这份建议没有改变现有标准。</div>`}</div>
        <div class="divider"></div>
        <div class="panel-head" style="margin-bottom:10px"><div><h3 class="panel-title" style="font-size:14px"><span class="bar"></span>用同一批案例试一试：旧版 ${esc(p.base_version)} vs 改进版 ${esc(p.candidate_version)}</h3><div class="panel-sub">只用 3 个教学案例做回测，用来展示改前改后的差别，不代表真实矿山的准确率。</div></div></div>
        <div class="metric-compare">
          <div><span>误报次数（越少越好）</span><b>${b.fp} → <span class="${c.fp <= b.fp ? "better" : "worse"}">${c.fp}</span></b><small>${c.fp < b.fp ? `少误报 ${b.fp - c.fp} 次` : c.fp === b.fp ? "没有变化" : "误报增多"}</small></div>
          <div><span>报出的提醒里，有多少是真的</span><b>${percent(b.precision)} → <span class="${c.precision >= b.precision ? "better" : "worse"}">${percent(c.precision)}</span></b><small>${c.precision > b.precision ? "↑ 提醒更准了" : c.precision === b.precision ? "持平" : "↓ 有所下降"}</small></div>
          <div><span>真正的异常，有没有漏掉</span><b>${percent(b.recall)} → <span class="${c.recall >= b.recall ? "better" : "worse"}">${percent(c.recall)}</span></b><small>${c.recall >= b.recall ? "真实的危险一个没漏" : "有真实异常被漏掉"}</small></div>
          <div><span>综合得分（F1）</span><b>${percent(b.f1)} → <span class="${c.f1 >= b.f1 ? "better" : "worse"}">${percent(c.f1)}</span></b><small>真异常抓住 ${c.tp} 个 · 误报 ${c.fp} 个</small></div>
        </div>
        <div class="table-wrap"><table class="benchmark-table"><thead><tr><th>测试情况</th><th>本来应该怎样</th><th>旧版 ${esc(p.base_version)}</th><th>改进版 ${esc(p.candidate_version)}</th><th>遇到异常读数怎么办</th></tr></thead><tbody>${details}</tbody></table></div>
        ${buttons}
      </div>
    </section>`;
  }

  function renderWork() {
    const w = S.work;
    if (!w.rules) return `<div class="loading-panel"><div class="spinner"></div><span>正在加载处理记录与改进建议…</span></div>`;
    const active = w.rules.active;
    const proposalsHtml = w.proposals.length ? w.proposals.map(renderProposal).join("") : `<section class="panel"><div class="empty-state"><div class="empty-ico">优</div><b>还没有改进建议</b><p>项目没有预置工单或反馈，所以当前没有可提出的规则改进。只有当你上传并确认了连续观测、实际运行风险分析并提交误报反馈后，系统才会根据你的反馈生成建议与回测。</p><button class="btn primary small" data-action="navigate" data-page="interfaces">去上传截图 →</button></div></section>`;
    const ordersHtml = w.orders.length ? w.orders.map(wo => {
      const fb = wo.feedback?.[0];
      return `<div class="wo-list-item" data-action="open-run" data-id="${wo.run_id}"><div><b><span class="mono" style="color:#0f766e;font-size:11px">${esc(wo.code)}</span> ${esc(wo.title)}</b><small>${wo.status === "awaiting_feedback" ? "还没反馈处理结果，点这里打开分析结果填写" : fb ? `你的反馈：${esc(OUTCOME_LABEL[fb.outcome] || fb.outcome)} · ${esc(fmtTime(fb.created_at))}` : "已处理完成"} · 批准人 ${esc(wo.created_by || "—")}</small></div><div class="flex">${levelPill(wo.risk_level)}<span class="pill ${wo.status === "awaiting_feedback" ? "orange" : "green"}">${wo.status === "awaiting_feedback" ? "等你反馈" : "已完成"}</span></div></div>`;
    }).join("") : `<div class="empty-state" style="padding:24px 15px"><b>还没有处理工单</b><p>没有预置示例工单。只有你运行风险分析并人工批准后，这里才会出现记录。</p></div>`;
    const versionCards = w.rules.versions.map(v => `<div class="version-card ${v.status === "active" ? "active" : ""}"><div class="version-head"><span class="version-no">${esc(v.version)}</span><span class="pill ${v.status === "active" ? "green" : "gray"}">${v.status === "active" ? "正在使用" : "旧版 · 已停用"}</span></div><p>${v.version === "v2" ? "根据一次误报反馈改进：连续达标才提醒，橙色/红色还需要多个传感器互相印证。" : "默认基准规则：任意一个测点、一次读数超过预警线就会提醒。"}<br><span class="muted" style="font-size:10.5px">启用时间：${esc(fmtTime(v.activated_at || v.created_at))}</span></p></div>`).join("");
    return `
      ${howto("这一页怎么看", "这里有两类内容：上面是系统根据你的反馈提出的「改进建议」，下面是你处理过的工单。先看改进建议改了哪里、回测效果如何，再决定同不同意启用；每一条都有通俗解释。", "回到首页看全貌", "overview")}
      <div class="opt-grid">
        <div class="stack">
          ${S.justProposed ? `<div class="notice ok"><b>有一条新建议等你确认：</b>${esc(S.justProposed.proposal_code)} 已生成。先看看改了什么、回测效果怎么样，再决定是否启用。</div>` : ""}
          ${proposalsHtml}
          <section class="panel panel-pad">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>处理记录与你的反馈</h3><div class="panel-sub">每张处理工单和你的反馈都保存在这里 · 点一条可以回看当时 AI 是怎么判断的</div></div><span class="pill gray">${w.orders.length} 张</span></div>
            ${ordersHtml}
          </section>
        </div>
        <div class="stack">
          <section class="panel panel-pad">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>当前使用的预警标准</h3><div class="panel-sub">当前是 ${esc(active.version)} 版；下面的数字就是提醒门槛</div></div><span class="pill teal">${esc(active.version)}</span></div>
            ${ruleSummaryBlock(active)}
            <div class="flex mt-12"><span class="pill ${active.persistence?.enabled ? "green" : "gray"}">连续达到才提醒：${active.persistence?.enabled ? `已启用 · 连续 ${active.persistence.min_consecutive} 次` : "未启用"}</span><span class="pill ${active.corroboration?.enabled ? "green" : "gray"}">多个传感器互相印证：${active.corroboration?.enabled ? "已启用 · 橙色/红色需要" : "未启用"}</span></div>
            <p class="small-text muted mt-12" style="line-height:1.85">${active.persistence?.enabled ? `${esc(active.version)} 版在旧版基础上增加：同一测点连续多次超标才提醒；橙色、红色还需要同区域另一类传感器也出现异常。数值门槛没有变。` : `${esc(active.version)} 版是默认基准规则：任何一个测点只要一次读数超过预警线，就会给出对应颜色的提醒。`}</p>
            <div class="notice warn mt-12" style="font-size:11px">以上是教学演示标准，用来展示系统怎么工作，不是矿山正式规定，不能用于真实预警。</div>
          </section>
          <section class="panel panel-pad">
            <div class="panel-head"><div><h3 class="panel-title"><span class="bar"></span>预警标准的版本记录</h3><div class="panel-sub">每次改动都要经过你同意，旧版本会保留备查</div></div></div>
            <div class="stack">${versionCards}</div>
          </section>
        </div>
      </div>`;
  }

  /* ============================================================
   * Mutations
   * ============================================================ */
  async function analyzeEvidence(id) {
    if (S.busy) return;
    S.busy = `analyze-${id}`;
    render();
    try {
      const res = await api(`/api/evidence/${id}/analyze`, { method: "POST", body: {} });
      await refreshCore();
      const mode = res.analysis._meta?.analysis_mode;
      toast(`这张图重新看完了：整理出 ${res.inserted} 条读数，已保存。${mode === "offline_replay" ? "（演示模式）" : ""}`, "success");
    } catch (err) { toast(err.message, "error"); }
    finally { S.busy = null; render(); }
  }

  async function resetAll() {
    if (!window.confirm("确定清空全部数据吗？这会删除所有业务数据（截图、识图草稿与确认读数、分析、工单、反馈、改进建议和对话记录），恢复空白项目。模型配置和 API Key 会保留。")) return;
    S.busy = "reset";
    try {
      await api("/api/demo/reset", { method: "POST", body: {} });
      S.page = "chat"; S.currentRun = null; S.analytics = null; S.obs = null; S.obsQuery = ""; S.obsSource = "";
      S.scenario = "multi"; S.selectedEvidence = "fig09"; S.highlightProposal = null; S.justProposed = null; S.work = { proposals: [], orders: [], rules: null };
      S.visited = new Set(["chat"]);
      S.localAnalysis = null; S.localDrafts = []; S.localHistory = []; S.localBusy = false; S.localError = "";
      S.chatConversationId = null; S.chatMessages = []; S.chatConversations = []; S.chatDraft = ""; S.chatAttachment = null; S.chatBusy = false; S.chatBusyAttachment = false; S.chatError = "";
      S.modelSettingsOpen = false; S.modelForm = null; S.modelTest = null; S.modelSaving = false;
      await boot();
      toast("全部业务数据已清空，项目已恢复空白状态，并开始一段新对话。", "success");
    } catch (err) { toast(err.message, "error"); }
    finally { S.busy = null; }
  }

  async function approveProposal(id) {
    if (S.busy) return;
    S.busy = `proposal-${id}`;
    render();
    try {
      const res = await api(`/api/proposals/${id}/approve`, { method: "POST", body: { actor: "演示指导教师" } });
      await refreshCore();
      await loadWork();
      toast(`已同意：预警标准 ${res.active_rule.version} 开始生效，旧版本已保留备查。`, "success");
    } catch (err) { toast(err.message, "error"); }
    finally { S.busy = null; render(); }
  }

  async function rejectProposal(id) {
    if (S.busy) return;
    S.busy = `proposal-${id}`;
    render();
    try {
      await api(`/api/proposals/${id}/reject`, { method: "POST", body: { actor: "演示指导教师" } });
      await refreshCore();
      await loadWork();
      toast("已选择暂不采用，当前预警标准保持不变。", "success");
    } catch (err) { toast(err.message, "error"); }
    finally { S.busy = null; render(); }
  }

  /* ============================================================
   * Events
   * ============================================================ */
  document.addEventListener("click", async event => {
    if (event.target && (event.target.id === "local-file" || event.target.id === "chat-file")) return;
    if (event.target && event.target.classList && event.target.classList.contains("model-backdrop")) { closeModelSettings(); return; }
    const el = event.target.closest("[data-action]");
    if (!el) return;
    if (el.disabled) return;
    const action = el.dataset.action;
    try {
      if (action === "navigate") { await navigate(el.dataset.page); }
      else if (action === "open-evidence") { S.selectedEvidence = el.dataset.id; await navigate("interfaces"); }
      else if (action === "analyze-evidence") { await analyzeEvidence(el.dataset.id); }
      else if (action === "scenario") {
        const key = el.dataset.scenario, sc = SCENARIOS[key];
        S.scenario = key; S.decisionForm = { as_of: sc.as_of(), zone: sc.zone() };
        S.currentRun = null; S.justProposed = null;
        render();
      }
      else if (action === "run-agent") { await runAgent(); }
      else if (action === "open-run") { await openRun(Number(el.dataset.id)); }
      else if (action === "approve-run") { await approveCurrentRun(); }
      else if (action === "goto-proposal") {
        S.highlightProposal = Number(el.dataset.id);
        S.justProposed = null;
        await navigate("work");
      }
      else if (action === "approve-proposal") { await approveProposal(Number(el.dataset.id)); }
      else if (action === "reject-proposal") { await rejectProposal(Number(el.dataset.id)); }
      else if (action === "rerun-trend") { S.analytics = null; await navigate("trend"); }
      else if (action === "obs-source") {
        S.obsSource = el.dataset.value || "";
        await loadObservations(); render();
      }
      else if (action === "chat-suggest") { await sendChat(el.dataset.text || ""); }
      else if (action === "chat-pick-file") { if (!S.chatBusy) $("#chat-file")?.click(); }
      else if (action === "chat-attach-remove") { if (!S.chatBusy) { S.chatAttachment = null; S.chatError = ""; render(); } }
      else if (action === "chat-action") { await runChatAction(el); }
      else if (action === "reset-demo") { await resetAll(); }
      else if (action === "model-settings") { openModelSettings(); }
      else if (action === "model-close") { closeModelSettings(); }
      else if (action === "model-clear") { await clearSavedModelSettings(); }
      else if (action === "local-pick") {
        if (!S.localBusy && el.id === "local-drop") $("#local-file")?.click();
      }
      else if (action === "local-add-draft") {
        if (S.localBusy || !S.localAnalysis) return;
        const fallbackTime = localDraftTime(S.localAnalysis.created_at);
        S.localDrafts.push({ temp_id: `manual-${Date.now()}`, point_id: "IMG-P1", point_name: "新截图测点", metric: "cumulative_displacement_mm", value: "", unit: "mm", observed_at: fallbackTime, confidence: null, raw_text: "人工从识别文字补录", unit_assumed: false, needs_review: true });
        render();
      }
      else if (action === "local-remove-draft") {
        if (S.localBusy) return;
        S.localDrafts = S.localDrafts.filter(r => r.temp_id !== el.dataset.tempId);
        render();
      }
      else if (action === "local-confirm") { await confirmLocalDrafts(); }
      else if (action === "local-discard") { await discardLocalAnalysis(); }
      else if (action === "local-open") { await openLocalHistory(Number(el.dataset.id)); }
    } catch (err) { toast(err.message, "error"); }
  });

  document.addEventListener("change", async event => {
    const el = event.target;
    try {
      if (el.id === "analytics-point") { S.analyticsPoint = el.value; await loadAnalytics(); render(); }
      else if (el.id === "analytics-date") { S.analyticsDate = el.value; await loadAnalytics(); render(); }
      else if (el.id === "decision-zone") { S.decisionForm.zone = el.value; S.scenario = "custom"; render(); }
      else if (el.id === "decision-date") { S.decisionForm.as_of = el.value; S.scenario = "custom"; render(); }
      else if (el.id === "local-file") {
        const file = el.files && el.files[0];
        el.value = "";
        if (file) await analyzeLocalFile(file);
      }
      else if (el.id === "chat-file") {
        const file = el.files && el.files[0];
        el.value = "";
        if (file) await prepareChatAttachment(file);
      }
      else if (el.id === "model-preset" && S.modelForm) {
        const preset = MODEL_PRESETS[el.value];
        if (preset && el.value !== "custom") {
          S.modelForm.base_url = preset.base_url;
          S.modelForm.model = preset.model;
          S.modelForm.api_key = "";
          render();
        }
      }
      else if (el.name === "model-vision-engine" && S.modelForm) {
        S.modelForm.vision_engine = el.value === "llm" ? "llm" : "local";
        render();
      }
      else if (el.dataset && el.dataset.modelField === "enabled" && S.modelForm) {
        S.modelForm.enabled = el.checked;
      }
      else if (el.dataset && el.dataset.draftField === "metric") {
        const draft = S.localDrafts.find(x => x.temp_id === el.dataset.tempId);
        if (draft) {
          draft.metric = el.value;
          draft.unit = (LOCAL_METRICS.find(m => m[0] === el.value) || [])[2] || draft.unit;
          draft.unit_assumed = false;
          render();
        }
      }
    } catch (err) { toast(err.message, "error"); }
  });

  document.addEventListener("input", event => {
    const el = event.target;
    if (el.dataset && el.dataset.modelField && S.modelForm) {
      S.modelForm[el.dataset.modelField] = el.type === "checkbox" ? el.checked : el.value;
      return;
    }
    if (el.name === "feedback-outcome") S.feedback.outcome = el.value;
    else if (el.id === "chat-input") {
      S.chatDraft = el.value;
      el.style.height = "auto";
      el.style.height = Math.min(el.scrollHeight || 24, 168) + "px";
      const sendBtn = $(".chat-send-btn");
      if (sendBtn) sendBtn.disabled = S.chatBusy || (!el.value.trim() && !S.chatAttachment);
    }
    else if (el.id === "feedback-cause") S.feedback.cause = el.value;
    else if (el.id === "feedback-comment") S.feedback.comment = el.value;
    else if (el.id === "obs-q") S.obsQueryDraft = el.value;
    else if (el.dataset && el.dataset.draftField) {
      const draft = S.localDrafts.find(x => x.temp_id === el.dataset.tempId);
      if (draft) draft[el.dataset.draftField] = el.value;
    }
  });

  document.addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.target;
    try {
      if (form.id === "obs-search-form") {
        S.obsQuery = ($("#obs-q")?.value || "").trim();
        await loadObservations(); render();
      } else if (form.id === "feedback-form") {
        await submitFeedback(form);
      } else if (form.id === "chat-form") {
        await sendChat();
      } else if (form.id === "model-settings-form") {
        await saveModelSettings();
      }
    } catch (err) { toast(err.message, "error"); }
  });

  $("#reset-btn").addEventListener("click", resetAll);
  $("#new-chat-btn").addEventListener("click", newChat);

  // 拖拽或粘贴截图：只有当前在「看懂界面」页时才处理，直接在本机识别。
  document.addEventListener("dragover", event => {
    if (S.page === "interfaces" && event.target.closest && event.target.closest("#local-drop")) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    } else if (S.page === "chat" && event.target.closest && event.target.closest("#chat-form")) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    }
  });
  document.addEventListener("drop", async event => {
    if (S.page === "interfaces" && event.target.closest && event.target.closest("#local-drop")) {
      event.preventDefault();
      const file = event.dataTransfer?.files?.[0];
      if (file) await analyzeLocalFile(file);
    } else if (S.page === "chat" && event.target.closest && event.target.closest("#chat-form")) {
      event.preventDefault();
      const file = event.dataTransfer?.files?.[0];
      if (file) await prepareChatAttachment(file);
    }
  });
  document.addEventListener("paste", async event => {
    const items = Array.from(event.clipboardData?.items || []);
    const imageItem = items.find(x => String(x.type || "").startsWith("image/"));
    if (!imageItem) return;
    const file = imageItem.getAsFile();
    if (S.page === "chat" && !S.chatBusy && file) {
      event.preventDefault();
      await prepareChatAttachment(file);
    } else if (S.page === "interfaces" && !S.localBusy && file) {
      event.preventDefault();
      await analyzeLocalFile(file);
    }
  });
  document.addEventListener("keydown", event => {
    if (event.target?.id === "chat-input" && event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      sendChat();
      return;
    }
    if ((event.key === "Enter" || event.key === " ") && event.target?.id === "local-drop" && S.page === "interfaces" && !S.localBusy) {
      event.preventDefault();
      $("#local-file")?.click();
    }
  });

  boot();
})();
