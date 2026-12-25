/* 置信铃盾 CCIS 本地演示前端 */
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => Array.from(root.querySelectorAll(s));

const LS_SESSION = "ccis_session";
const LS_TOKENS = "ccis_tokens";
const LS_USED = "ccis_used";

const state = {
  sessionId: localStorage.getItem(LS_SESSION) || "",
  tokens: [],
  used: new Set(),
  dashboard: null,
  lastAppeal: null,
  experimentsLoaded: false,
  busy: false,
};

try { state.tokens = JSON.parse(localStorage.getItem(LS_TOKENS) || "[]"); } catch { state.tokens = []; }
try { state.used = new Set(JSON.parse(localStorage.getItem(LS_USED) || "[]")); } catch { state.used = new Set(); }

function randomHex(bytes = 16) {
  const b = new Uint8Array(bytes);
  crypto.getRandomValues(b);
  return Array.from(b, x => x.toString(16).padStart(2, "0")).join("");
}

function newSessionId() {
  return "sess_" + randomHex(10);
}

function saveTokens() {
  localStorage.setItem(LS_TOKENS, JSON.stringify(state.tokens));
  localStorage.setItem(LS_USED, JSON.stringify([...state.used]));
  if (state.sessionId) localStorage.setItem(LS_SESSION, state.sessionId);
}

async function sha256Hex(text) {
  if (!crypto?.subtle) throw new Error("当前浏览器不支持 Web Crypto，请用 Chrome/Edge 访问当前演示地址");
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, "0")).join("");
}

function toast(message, ok = true) {
  const el = $("#toast");
  el.textContent = message;
  el.style.borderColor = ok ? "rgba(67,215,255,.4)" : "rgba(255,116,116,.55)";
  el.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("show"), 3200);
}

async function api(path, options = {}) {
  const method = options.method || "GET";
  const opt = { method, headers: { "Content-Type": "application/json" } };
  if (options.body !== undefined) opt.body = JSON.stringify(options.body);
  const res = await fetch("api" + path, opt);
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
  if (!res.ok) throw new Error((data && (data.message || data.detail)) || `HTTP ${res.status}`);
  return data;
}

function fmtTime(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString("zh-CN", { hour12: false });
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function statePill(s) {
  const label = { NORMAL: "正常", SUSPECT: "疑似", BLOCKED: "确认拦截", COOLDOWN: "冷却中" }[s] || s;
  return `<span class="state ${esc(s)}">${esc(label)}</span>`;
}

function entropyText(cross) {
  if (!cross) return "—";
  const e = cross.entropy || {};
  return `归属地 ${Number(e.region ?? 0).toFixed(2)} · 时间窗 ${Number(e.time ?? 0).toFixed(2)} · 运营商 ${Number(e.carrier ?? 0).toFixed(2)}；类型一致 ${Number(cross.consistency ?? 0).toFixed(2)}，${cross.passed ? "通过" : "未通过"}`;
}

/* ---------- 令牌 ---------- */

async function makeToken(index) {
  const token = "ccis_" + randomHex(24);
  const digest = await sha256Hex(token);
  return { index, token, digest, issued_at: Math.floor(Date.now() / 1000) };
}

async function registerBatch(tokens) {
  if (!tokens.length) return { registered: 0, duplicates: 0 };
  const res = await api("/tokens/register", {
    method: "POST",
    body: {
      session_id: state.sessionId,
      tokens: tokens.map(t => ({ token_digest: t.digest, issued_at: t.issued_at })),
    },
  });
  if (res.error) throw new Error(res.error);
  return res;
}

async function ensureTokens(target = 20) {
  if (!state.sessionId) state.sessionId = newSessionId();
  if (state.tokens.length >= target) { renderTokens(); return; }
  const need = target - state.tokens.length;
  const created = [];
  for (let i = 0; i < need; i++) {
    created.push(await makeToken(state.tokens.length + i + 1));
  }
  await registerBatch(created);
  state.tokens.push(...created);
  saveTokens();
  renderTokens();
}

async function newSession() {
  state.sessionId = newSessionId();
  state.tokens = [];
  state.used = new Set();
  saveTokens();
  await ensureTokens(20);
  toast("已创建新演示会话，并注册 20 个匿名令牌");
}

function renderTokens() {
  const list = $("#tokenList");
  const count = $("#tokenCount");
  const session = $("#sessionId");
  if (session) session.value = state.sessionId;
  if (!list) return;
  count.textContent = `${state.tokens.length} / 20`;
  if (!state.tokens.length) {
    list.innerHTML = `<div class="timeline-empty">还没有令牌，点击“生成/补齐令牌”。</div>`;
  } else {
    list.innerHTML = state.tokens.map((t, i) => {
      const used = state.used.has(t.digest);
      return `<div class="token-row ${used ? "used" : ""}" title="${esc(t.digest)}">
        <span>#${String(i + 1).padStart(2, "0")}</span>
        <span>${esc(t.digest.slice(-14))}</span>
        <em>${used ? "已用" : "可用"}</em>
      </div>`;
    }).join("");
  }
  const sel = $("#tokenSelect");
  const current = sel.value;
  sel.innerHTML = state.tokens.map((t, i) =>
    `<option value="${esc(t.digest)}">#${String(i + 1).padStart(2, "0")} · ${esc(t.digest.slice(-12))}${state.used.has(t.digest) ? " · 已用" : ""}</option>`
  ).join("");
  if (current && state.tokens.some(t => t.digest === current)) sel.value = current;
  const hint = $("#tokenHint");
  if (hint) hint.textContent = "令牌原文只保存在本浏览器；服务端仅接收 SHA-256 摘要。";
}

/* ---------- 看板 ---------- */

async function loadDashboard() {
  try {
    const d = await api("/dashboard");
    state.dashboard = d;
    renderDashboard(d);
  } catch (e) {
    toast("看板加载失败：" + e.message, false);
  }
}

function renderDashboard(d) {
  const counts = d.state_counts || {};
  const nums = d.numbers || [];
  const totalMarks = nums.reduce((a, n) => a + Number(n.independent_count || 0), 0);
  $("#kpiMarks").textContent = totalMarks;
  $("#kpiBlocked").textContent = counts.BLOCKED || 0;
  $("#kpiCooldown").textContent = counts.COOLDOWN || 0;
  $("#kpiTokens").textContent = `${d.tokens.pool_consumed || 0} / ${d.tokens.pool_total || 0}`;
  $("#heroBlocked").textContent = counts.BLOCKED || 0;

  const tbody = $("#numberTable tbody");
  tbody.innerHTML = nums.length ? nums.map(n => `<tr data-number="${esc(n.number)}">
    <td><b>${esc(n.number)}</b></td>
    <td>${statePill(n.state)}</td>
    <td>${Number(n.reputation).toFixed(1)}</td>
    <td>${n.independent_count}</td>
    <td>v${n.version}</td>
  </tr>`).join("") : `<tr><td colspan="5" class="empty-state">暂无号码状态</td></tr>`;
  $$("#numberTable tbody tr").forEach(tr => {
    tr.addEventListener("click", () => {
      const number = tr.dataset.number;
      if (!number) return;
      $("#appealNumber").value = number;
      switchTab("version");
      loadNumberDetail(number);
    });
  });

  const events = d.events || [];
  $("#eventList").innerHTML = events.length ? events.map(e => {
    const kind = { CALL: "呼叫", REPORT: "上报", STATE_CHANGE: "状态", APPEAL: "申诉",
      DUPLICATE: "去重", COOLDOWN_BLOCK: "冷却", COOLDOWN_END: "冷却结束", CACHE: "缓存" }[e.kind] || e.kind;
    return `<div class="event"><i></i><div><b>${esc(kind)}</b><small>${esc(e.message)}</small></div><time>${fmtTime(e.created_at)}</time></div>`;
  }).join("") : `<div class="timeline-empty">暂无事件</div>`;

  const cache = (d.node && d.node.cache) || [];
  $("#cacheList").innerHTML = cache.length ? cache.map(c =>
    `<div class="cache-row"><b>${esc(c.number)}</b><span>本地规则 v${c.version}</span><em>命中拦截</em></div>`
  ).join("") : `<div class="timeline-empty">暂无本地拦截规则；发生一次 BLOCKED 呼叫后写入。</div>`;
  const log = (d.node && d.node.log) || [];
  $("#nodeLog").innerHTML = log.length ? log.slice(0, 6).map(l =>
    `<div>${fmtTime(l.at)} · ${esc(l.message)}</div>`
  ).join("") : "节点日志为空。";

  const s = d.settings || {};
  $("#prioWhite").textContent = (s.whitelist || []).join(", ") || "—";
  $("#prioSegment").textContent = (s.segment_allow || []).join(", ") || "—";
  $("#prioGlobal").textContent = s.global_mode === "block_all_suspect" ? "拦截全部疑似" : "仅拦截确认级";
}

/* ---------- 上报 ---------- */

function reportPayload(number, markType, timeWindow, region, carrier, digest) {
  return {
    number,
    mark_type: markType,
    time_window: timeWindow,
    token_digest: digest,
    origin_region: region,
    origin_carrier: carrier,
  };
}

async function reportOne(payload, { refresh = true, quiet = false } = {}) {
  const res = await api("/report", { method: "POST", body: payload });
  state.used.add(payload.token_digest);
  saveTokens();
  renderTokens();
  if (!quiet) renderReportResult(res);
  if (refresh) await loadDashboard();
  return res;
}

function renderReportResult(res) {
  const ns = res.number_state || {};
  const cross = ns.cross_validation || {};
  const counted = res.counted ? "计入独立数" : "未计入（去重/冷却）";
  $("#reportResult").innerHTML = `
    <div class="decision ${res.counted ? "ALLOW" : "WARN"}"><b>${res.accepted ? "已接收" : "拒绝"}</b>
      <span class="code">${esc(counted)}</span></div>
    <div>${esc(res.reason || "")}</div>
    <div class="row" style="margin-top:8px">号码 <b>${esc(ns.number || "")}</b> · 状态 ${statePill(ns.state)} · 独立数 <b>${ns.independent_count ?? 0}</b> · 信誉分 <b>${Number(ns.reputation ?? 0).toFixed(1)}</b> · 版本 <b>v${ns.version ?? 0}</b></div>
    <div class="mono">交叉验证：${esc(entropyText(cross))}</div>
    <div class="mono">${esc(ns.sip_header || "")}</div>`;
}

async function runScenario(kind) {
  if (state.busy) return;
  state.busy = true;
  try {
    await ensureTokens(20);
    const current = await api("/numbers/2001");
    if (kind === "legit") {
      if (current.state !== "NORMAL") {
        toast("2001 当前不是 NORMAL，请先点“重置演示”再运行合法分散场景", false);
        return;
      }
      const regions = ["枣庄", "济南", "青岛", "烟台", "潍坊", "临沂"];
      const carriers = ["移动", "联通", "电信"];
      for (let i = 0; i < 6; i++) {
        const t = state.tokens[i];
        await reportOne(reportPayload("2001", "fraud", `T${i + 1}`, regions[i], carriers[i % 3], t.digest),
          { refresh: false, quiet: true });
      }
      const final = await api("/numbers/2001");
      renderReportResult({ accepted: true, counted: true, reason: "6 个不同来源令牌已上报",
        number_state: final });
      $("#scenarioNote").textContent = "合法分散场景完成：独立数、信誉分、交叉验证三项同时满足，2001 应进入 BLOCKED。";
      toast("合法分散场景完成：查看状态是否晋升为 BLOCKED");
      switchTab("dashboard");
      await loadDashboard();
      return;
    }

    if (kind === "concentrated") {
      const t = state.tokens[6] || state.tokens[0];
      for (let i = 0; i < 10; i++) {
        await reportOne(reportPayload("2001", "fraud", "T1", "枣庄", "移动", t.digest),
          { refresh: false, quiet: true });
      }
      const final = await api("/numbers/2001");
      renderReportResult({ accepted: true, counted: false, reason: "同一令牌重复 10 次，仅首次计入",
        number_state: final });
      $("#scenarioNote").textContent = "集中刷标完成：看板 independent_count 不随 10 次重复增加；mark_raw 仍保留审计记录（counted=0）。";
      toast("集中刷标完成：independent_count 保持去重后的结果");
      await loadDashboard();
      return;
    }

    if (kind === "cooldown") {
      if (current.state !== "COOLDOWN") {
        toast("请先在“申诉与版本”页对 2001 发起申诉，再运行冷却重刷", false);
        return;
      }
      const regions = ["枣庄", "济南", "青岛", "烟台", "潍坊", "临沂"];
      let last = null;
      for (let i = 0; i < 6; i++) {
        const t = state.tokens[i];
        last = await reportOne(reportPayload("2001", "fraud", `T${i + 1}`, regions[i], "移动", t.digest),
          { refresh: false, quiet: true });
      }
      renderReportResult(last);
      $("#scenarioNote").textContent = "冷却重刷完成：旧令牌已消费，期间上报只写审计、不增加独立数；无法二次晋升。";
      toast("冷却重刷完成：独立数保持 0 或远低于阈值");
      await loadDashboard();
    }
  } catch (e) {
    toast("场景执行失败：" + e.message, false);
  } finally {
    state.busy = false;
  }
}

/* ---------- 呼叫 ---------- */

async function makeCall(caller, callee) {
  const res = await api("/call", { method: "POST", body: { caller, callee } });
  renderCallResult(res);
  await loadDashboard();
}

function renderCallResult(res) {
  const cloud = res.cloud || {};
  const node = res.node || {};
  const cls = res.decision === "BLOCK" ? "BLOCK" : res.decision === "ALLOW" ? "ALLOW" : "WARN";
  $("#callResult").innerHTML = `
    <div class="decision ${cls}"><b>${esc(res.decision)}</b><span class="code">SIP ${res.sip_code}</span></div>
    <div>${esc(res.reason)}</div>
    <div class="row" style="margin-top:8px">主叫 <b>${esc(res.caller)}</b> → 被叫 <b>${esc(res.callee)}</b> · 云端状态 <b>${esc(cloud.state_label || cloud.state)}</b> · 独立数 <b>${cloud.independent_count ?? 0}</b> · 版本 <b>v${cloud.version ?? 0}</b></div>
    <div class="mono">${esc(res.sip_header || "")}</div>
    <div class="mono">节点动作：${esc(node.action || "—")}${node.local_version ? `；本地版本 v${node.local_version}` : ""}</div>
    <div class="muted" style="margin-top:8px">${esc(res.notice || "")}</div>`;
  $("#traceBox").innerHTML = `
    <div>1. 查询公共号码库：state=${esc(cloud.state || "")}, score=${Number(cloud.reputation || 0).toFixed(1)}, ver=${cloud.version || 0}</div>
    <div>2. 本地缓存比对：${esc(node.action || "—")}${node.local_version ? `（本地 v${node.local_version}）` : ""}</div>
    <div>3. 优先级裁决：${esc(res.reason)}</div>
    <div>4. 执行结果：${esc(res.decision)} / SIP ${res.sip_code}</div>`;
}

/* ---------- 申诉与版本 ---------- */

async function loadNumberDetail(number) {
  try {
    const d = await api(`/numbers/${number}`);
    const cross = d.cross_validation || {};
    const cool = Number(d.cooldown_remaining || 0);
    $("#versionPanel").innerHTML = `
      <div class="version-big">v${d.version}</div>
      <div class="row"><span>号码</span><b>${esc(d.number)}</b></div>
      <div class="row"><span>状态</span><b>${statePill(d.state)}</b></div>
      <div class="row"><span>信誉分</span><b>${Number(d.reputation).toFixed(1)}</b></div>
      <div class="row"><span>独立数</span><b>${d.independent_count}</b></div>
      <div class="row"><span>冷却剩余</span><b>${cool ? cool + " 秒" : "—"}</b></div>
      <div class="row"><span>回滚关联摘要</span><b>${d.consumed_digest_count || 0} 个</b></div>
      <div class="mono" style="margin-top:10px">${esc(entropyText(cross))}</div>
      <div class="mono">${esc(d.sip_header)}</div>`;
    if (!state.lastAppeal || state.lastAppeal.number !== number) {
      if (d.state === "COOLDOWN") {
        $("#versionTimeline").innerHTML = `
          <div class="timeline-item"><i></i><div><b>当前处于冷却期</b><div>申诉已使旧规则失效，信誉分恢复初值</div></div><time>v${d.version}</time></div>
          <div class="timeline-item"><i></i><div><b>回滚关联摘要</b><div>${d.consumed_digest_count || 0} 个已消费摘要绑定到 v${d.version}</div></div><time>已绑定</time></div>
          <div class="timeline-item"><i></i><div><b>失效广播</b><div>本地缓存规则应已清除；可执行周期审计复核</div></div><time>已广播</time></div>
          <div class="timeline-item"><i></i><div><b>冷却期满</b><div>恢复计数资格，但旧令牌不能复用，须重新满足三项判据</div></div><time>${cool ? cool + " 秒后" : "已结束"}</time></div>`;
      } else {
        $("#versionTimeline").innerHTML = `<div class="timeline-empty">当前号码版本 v${d.version}；发起申诉后将展示回滚、广播、缓存清除和再次呼叫的时间线。</div>`;
      }
    }
  } catch (e) {
    toast("号码详情加载失败：" + e.message, false);
  }
}

async function appeal() {
  const number = $("#appealNumber").value;
  const reason = $("#appealReason").value || "模拟申诉成立";
  try {
    const res = await api("/appeal", { method: "POST", body: { number, reason } });
    state.lastAppeal = res;
    $("#versionTimeline").innerHTML = `
      <div class="timeline-item"><i></i><div><b>申诉受理</b><div>${esc(reason)}</div></div><time>${fmtTime(Date.now() / 1000)}</time></div>
      <div class="timeline-item"><i></i><div><b>状态回滚</b><div>BLOCKED → COOLDOWN，信誉分恢复初值</div></div><time>即时</time></div>
      <div class="timeline-item"><i></i><div><b>版本递增</b><div>v${res.version}，绑定 ${res.consumed_digest_count} 个已消费摘要</div></div><time>即时</time></div>
      <div class="timeline-item"><i></i><div><b>失效广播</b><div>节点动作 ${esc(res.node.action)}${res.node.local_version ? `，清除本地 v${res.node.local_version}` : ""}</div></div><time>即时</time></div>
      <div class="timeline-item"><i></i><div><b>再次呼叫</b><div>本地规则已失效，下一次呼叫将回退云端实时状态</div></div><time>下一步</time></div>`;
    toast(`申诉成立：${number} 进入 COOLDOWN，版本 v${res.version}`);
    await loadNumberDetail(number);
    await loadDashboard();
  } catch (e) {
    toast("申诉失败：" + e.message, false);
  }
}

/* ---------- 实验数据 ---------- */

async function loadExperiments() {
  if (state.experimentsLoaded) return;
  try {
    const d = await api("/experiments");
    $("#expDisclaimer").textContent = d.disclaimer;
    $("#expTable tbody").innerHTML = (d.rows || []).map(r => `<tr>
      <td>${esc(r.scheme)}</td><td>${esc(r.false_block)}</td><td>${esc(r.spam_promotion)}</td>
      <td>${esc(r.count_bias)}</td><td>${esc(r.residual_after_broadcast)}</td></tr>`).join("");
    $("#expBoundary").textContent = d.boundary;
    state.experimentsLoaded = true;
  } catch (e) {
    toast("实验数据加载失败：" + e.message, false);
  }
}

/* ---------- 导航与事件 ---------- */

function switchTab(name) {
  $$(".tab").forEach(t => t.classList.toggle("active", t.dataset.tab === name));
  $$(".page").forEach(p => p.classList.toggle("active", p.id === `page-${name}`));
  if (name === "dashboard") loadDashboard();
  if (name === "mark") renderTokens();
  if (name === "version") loadNumberDetail($("#appealNumber").value);
  if (name === "experiments") loadExperiments();
}

function bind() {
  $$(".tab").forEach(t => t.addEventListener("click", () => switchTab(t.dataset.tab)));

  $("#btnReport").addEventListener("click", async () => {
    try {
      const digest = $("#tokenSelect").value;
      if (!digest) { toast("请先生成令牌", false); return; }
      const res = await reportOne(reportPayload(
        $("#markNumber").value, $("#markType").value, $("#timeWindow").value,
        $("#region").value, $("#carrier").value, digest
      ));
      toast(res.counted ? "标记已计入独立数" : "标记已接收，但未计入独立数");
    } catch (e) { toast("上报失败：" + e.message, false); }
  });

  $("#btnGenTokens").addEventListener("click", async () => {
    try { await ensureTokens(20); toast("令牌已补齐"); } catch (e) { toast("生成失败：" + e.message, false); }
  });
  $("#btnNewSession").addEventListener("click", async () => {
    try { await newSession(); } catch (e) { toast("新建会话失败：" + e.message, false); }
  });

  $$(".scenario").forEach(b => b.addEventListener("click", () => runScenario(b.dataset.scenario)));

  $("#btnCall").addEventListener("click", async () => {
    try { await makeCall($("#caller").value, $("#callee").value); } catch (e) { toast("呼叫失败：" + e.message, false); }
  });
  $("#btnCallAfterAppeal").addEventListener("click", async () => {
    if (!state.lastAppeal) { toast("请先在“申诉与版本”页发起一次申诉", false); return; }
    $("#caller").value = state.lastAppeal.number;
    switchTab("call");
    try { await makeCall(state.lastAppeal.number, "1000"); } catch (e) { toast("呼叫失败：" + e.message, false); }
  });

  $("#btnAppeal").addEventListener("click", appeal);
  $("#btnFastForward").addEventListener("click", async () => {
    try {
      const res = await api(`/demo/fast-forward/${$("#appealNumber").value}`, { method: "POST" });
      toast(res.message || "已快进冷却期", res.ok !== false);
      await loadNumberDetail($("#appealNumber").value);
      await loadDashboard();
    } catch (e) { toast("快进失败：" + e.message, false); }
  });

  async function audit() {
    try {
      const res = await api("/node/audit", { method: "POST" });
      toast(`周期审计完成：清除 ${res.removed.length} 条落后规则`);
      await loadDashboard();
    } catch (e) { toast("审计失败：" + e.message, false); }
  }
  $("#btnAudit").addEventListener("click", audit);
  $("#btnAudit2").addEventListener("click", audit);

  $("#btnReset").addEventListener("click", async () => {
    if (!confirm("重置演示数据？号码状态、事件和令牌池都会清空，并重新注册本会话令牌。")) return;
    try {
      await api("/demo/reset", { method: "POST" });
      state.tokens = []; state.used = new Set(); state.lastAppeal = null;
      state.sessionId = newSessionId();
      saveTokens();
      await ensureTokens(20);
      await loadDashboard();
      $("#versionTimeline").innerHTML = `<div class="timeline-empty">已重置。发起申诉后观察版本号、状态与缓存变化。</div>`;
      $("#versionPanel").innerHTML = `<div class="empty-state">等待申诉。</div>`;
      toast("演示数据已重置");
    } catch (e) { toast("重置失败：" + e.message, false); }
  });

  $("#appealNumber").addEventListener("change", () => loadNumberDetail($("#appealNumber").value));
}

async function boot() {
  if (!state.sessionId) state.sessionId = newSessionId();
  saveTokens();
  try {
    if (state.tokens.length === 0) {
      await ensureTokens(20);
    } else {
      await registerBatch(state.tokens);
      renderTokens();
    }
  } catch (e) {
    toast("令牌初始化失败：" + e.message + "；可点“新演示会话”", false);
  }
  bind();
  await loadDashboard();
  renderTokens();
  const initialTab = new URLSearchParams(location.search).get("tab");
  if (initialTab && document.querySelector(`[data-tab="${initialTab}"]`)) switchTab(initialTab);
  const autoplay = new URLSearchParams(location.search).get("autoplay");
  if (autoplay === "call") setTimeout(() => $("#btnCall").click(), 1200);
  else if (autoplay) setTimeout(() => runScenario(autoplay), 1200);
  setInterval(() => {
    if ($("#page-dashboard").classList.contains("active")) loadDashboard();
  }, 5000);
}

boot();
