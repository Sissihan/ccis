/* 置信铃盾 CCIS 管理后台 / 客服工作台 */
const TOKEN_KEY = "ccis_admin_token";
let currentUser = null;
let currentTab = "overview";
let openTicketNo = "";

function q(id) { return document.getElementById(id); }
function show(el) { el && el.classList.remove("product-hide"); }
function hide(el) { el && el.classList.add("product-hide"); }
function esc(v) {
  return String(v == null ? "" : v).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}
function fmtTime(ts) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("zh-CN", {hour12: false});
}
function toast(msg) {
  const el = q("toast"); el.textContent = msg; el.classList.add("show");
  clearTimeout(window.__toast); window.__toast = setTimeout(() => el.classList.remove("show"), 2600);
}
function badge(status) {
  const s = String(status || "").toLowerCase();
  const label = {new:"待受理",open:"待受理",triaged:"已受理",investigating:"调查中",resolved:"已处理",rejected:"已驳回",closed:"已关闭",submitted:"待复核",reviewing:"复核中",approved:"已通过"}[s] || status;
  return `<span class="badge ${s}">${esc(label)}</span>`;
}
function priorityBadge(p) {
  return `<span class="badge priority-${esc(p)}">${p === 1 ? "高" : p === 3 ? "低" : "中"}</span>`;
}
function scorePill(score, status) {
  const s = String(status || "").toLowerCase();
  return `<span class="score-pill ${s === "pass" ? "pass" : s === "warn" ? "warn" : "fail"}">${esc(score)} · ${s === "pass" ? "通过" : s === "warn" ? "关注" : "不合格"}</span>`;
}
function token() { return localStorage.getItem(TOKEN_KEY) || ""; }

async function api(path, options = {}) {
  const headers = Object.assign({}, options.headers || {});
  if (token()) headers["Authorization"] = "Bearer " + token();
  if (options.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const res = await fetch("api" + path, Object.assign({}, options, {headers}));
  let body = null;
  try { body = await res.json(); } catch (e) {}
  if (res.status === 401) {
    localStorage.removeItem(TOKEN_KEY);
    showLogin();
  }
  if (!res.ok) {
    const d = (body && body.detail) || body || {};
    throw new Error(d.message || d.code || `请求失败（${res.status}）`);
  }
  return body;
}

function showLogin() {
  currentUser = null;
  hide(q("appView")); show(q("loginView"));
}
function showApp(user) {
  currentUser = user;
  show(q("appView")); hide(q("loginView"));
  q("roleBadge").textContent = `${user.role_label} · ${user.display_name}`;
  q("roleBadge").className = "product-badge " + (user.role === "admin" ? "green" : "amber");
  q("whoami").textContent = `当前账号 ${user.username}（${user.role_label}）· 单租户 default`;
  refreshAll();
}

async function login() {
  hide(q("loginError"));
  const username = q("loginUser").value.trim();
  const password = q("loginPass").value;
  if (!username || !password) { showLoginError("请输入账号和密码"); return; }
  try {
    const r = await fetch("api/admin/login", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({username, password})
    });
    const body = await r.json();
    if (!r.ok) throw new Error((body.detail && body.detail.message) || body.detail || "登录失败");
    localStorage.setItem(TOKEN_KEY, body.token);
    showApp(body.user);
    toast("已登录");
  } catch (e) { showLoginError(e.message); }
}
function showLoginError(msg) {
  const el = q("loginError"); el.textContent = msg; show(el);
}

async function restore() {
  if (!token()) { showLogin(); return; }
  try {
    const r = await api("/me");
    showApp(r.user);
  } catch (e) { showLogin(); }
}

async function logout() {
  try { await api("/logout", {method: "POST"}); } catch (e) {}
  localStorage.removeItem(TOKEN_KEY); showLogin(); toast("已退出");
}

function switchTab(tab) {
  currentTab = tab;
  document.querySelectorAll(".product-tab").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  ["overview", "tickets", "appeals", "integration", "qa", "settings", "audit"].forEach(t => {
    const el = q("page-" + t); if (el) el.classList.toggle("product-hide", t !== tab);
  });
  if (tab === "overview") loadOverview();
  if (tab === "tickets") loadTickets();
  if (tab === "appeals") loadAppeals();
  if (tab === "integration") loadIntegration();
  if (tab === "qa") loadQa();
  if (tab === "settings") loadSettings();
  if (tab === "audit") loadAudit();
}

async function refreshAll() {
  try { await loadOverview(); } catch (e) { toast(e.message); }
  if (currentTab === "tickets") loadTickets();
  if (currentTab === "appeals") loadAppeals();
  if (currentTab === "integration") loadIntegration();
  if (currentTab === "qa") loadQa();
  if (currentTab === "settings") loadSettings();
  if (currentTab === "audit") loadAudit();
}

async function loadOverview() {
  const d = await api("/overview");
  const cc = d.complaint_counts || {}, ac = d.appeal_counts || {}, sc = d.state_counts || {};
  q("mOpen").textContent = d.open_tickets || 0;
  q("mComplaints").textContent = Object.values(cc).reduce((a, b) => a + b, 0);
  q("mAppeals").textContent = (ac.SUBMITTED || 0) + (ac.REVIEWING || 0);
  q("mBlocked").textContent = sc.BLOCKED || 0;
  q("recentTickets").innerHTML = (d.recent_tickets || []).map(t => `
    <tr onclick="openTicket('${esc(t.ticket_no)}')">
      <td class="mono">${esc(t.ticket_no)}</td><td>${esc(t.number_masked || t.number)}</td>
      <td>${esc(t.category_label || "申诉")}</td><td>${priorityBadge(t.priority)}</td>
      <td>${badge(t.status)}</td><td>${fmtTime(t.created_at)}</td>
    </tr>`).join("") || `<tr><td colspan="6" class="empty">暂无工单</td></tr>`;
  q("recentAudit").innerHTML = (d.recent_audit || []).map(a => `
    <div class="tl-item"><i></i><div><b>${esc(a.action)}</b><small>${esc(a.actor)} · ${esc(a.target || "—")}</small></div><time>${fmtTime(a.created_at)}</time></div>`
  ).join("") || `<div class="empty">暂无审计记录</div>`;
  const node = d.node || {};
  const cache = node.cache || [];
  q("nodeCache").innerHTML = cache.length ? cache.map(c => `<div class="kv"><span>${esc(c.number)}</span><b>v${esc(c.version)}</b></div>`).join("") :
    `<div class="empty">节点缓存为空</div>`;
  q("nodeCache").className = "";
}

async function loadTickets() {
  const status = q("ticketStatus").value;
  const search = q("ticketSearch").value.trim();
  const params = new URLSearchParams();
  if (status) params.set("status", status);
  if (search) params.set("q", search);
  const d = await api("/tickets?" + params.toString());
  q("ticketCount").textContent = `${d.items.length} 条`;
  q("ticketTable").innerHTML = d.items.map(t => `
    <tr onclick="openTicket('${esc(t.ticket_no)}')">
      <td class="mono">${esc(t.ticket_no)}</td><td>${esc(t.number_masked || t.number)}</td>
      <td>${esc(t.category_label || "申诉")}</td><td>${priorityBadge(t.priority)}</td>
      <td>${badge(t.status)}</td><td>${fmtTime(t.created_at)}</td>
    </tr>`).join("") || `<tr><td colspan="6" class="empty">没有符合条件的工单</td></tr>`;
}

async function openTicket(ticketNo) {
  switchTab("tickets");
  openTicketNo = ticketNo;
  const d = await api("/tickets/" + encodeURIComponent(ticketNo));
  const t = d.item;
  switchTab("tickets");
  show(q("ticketDetail"));
  const c = t.complaint || {}, a = t.appeal || {}, ns = t.number_state || {};
  const isAdmin = currentUser && currentUser.role === "admin";
  const final = ["RESOLVED", "REJECTED", "CLOSED"].includes(t.status);
  const ec = t.evidence_check || {};
  const evidenceBlock = ec.check_id ? `
    <div class="detail-card" style="margin-top:12px">
      <h4>自动证据核验 <span class="hint">${esc(ec.engine || "rule-v1")}</span></h4>
      <div class="detail-row"><span>核验结果</span><b>${scorePill(ec.score, ec.status)}</b></div>
      ${(ec.findings || []).map(f => `<div class="detail-row"><span>${esc(f.level)} · ${esc(f.code)}</span><b>${esc(f.detail)}</b></div>`).join("")}
    </div>` : `<div class="detail-card" style="margin-top:12px"><h4>自动证据核验</h4><div class="empty">尚未核验</div></div>`;
  const qa = t.qa_review || {};
  const qaBlock = qa.review_id ? `
    <div class="detail-card" style="margin-top:12px">
      <h4>工单质检 <span class="hint">${esc(qa.reviewer || "rule-v1")}</span></h4>
      <div class="detail-row"><span>质检结果</span><b>${scorePill(qa.score, qa.status)}</b></div>
      ${(qa.dimensions || []).map(d => `<div class="detail-row"><span>${esc(d.label)}</span><b>${esc(d.score)} / 100</b></div>`).join("")}
      ${(qa.flags || []).length ? `<div class="detail-row"><span>问题标签</span><b>${(qa.flags || []).map(f => `<span class="tag">${esc(f)}</span>`).join("")}</b></div>` : ""}
    </div>` : `<div class="detail-card" style="margin-top:12px"><h4>工单质检</h4><div class="empty">处理完成后自动生成，也可手动运行</div></div>`;
  const complaintBlock = c.complaint_id ? `
    <div class="detail-card">
      <h4>投诉内容</h4>
      <div class="detail-row"><span>投诉类型</span><b>${esc(c.category_label)}</b></div>
      <div class="detail-row"><span>号码</span><b>${esc(c.number)}（展示脱敏：${esc(c.number_masked)}）</b></div>
      <div class="detail-row"><span>描述</span><b>${esc(c.description)}</b></div>
      <div class="detail-row"><span>证据说明</span><b>${esc(c.evidence_text || "未提供")}</b></div>
      <div class="detail-row"><span>联系方式</span><b>${esc(c.contact_masked || "未提供（脱敏）")}</b></div>
      <div class="detail-row"><span>提交时间</span><b>${fmtTime(c.created_at)}</b></div>
    </div>` : "";
  const appealBlock = a.appeal_id ? `
    <div class="detail-card" style="margin-top:12px">
      <h4>申诉内容</h4>
      <div class="detail-row"><span>申诉编号</span><b>${esc(a.appeal_no)}</b></div>
      <div class="detail-row"><span>理由</span><b>${esc(a.reason)}</b></div>
      <div class="detail-row"><span>证据说明</span><b>${esc(a.evidence_text || "未提供")}</b></div>
      <div class="detail-row"><span>复核状态</span><b>${esc(a.status_label)}</b></div>
    </div>` : "";
  q("ticketDetailMain").innerHTML = `
    <div class="panel-head"><div><span class="kicker">TICKET DETAIL</span><h3>${esc(t.ticket_no)}</h3></div>${badge(t.status)}</div>
    <div class="detail-grid" style="grid-template-columns:1fr">
      <div class="detail-card">
        <h4>工单信息</h4>
        <div class="detail-row"><span>号码状态</span><b>${esc(ns.state_label || ns.state)} · v${esc(ns.version)} · 独立数 ${esc(ns.independent_count)} · 信誉 ${esc(ns.reputation)}</b></div>
        <div class="detail-row"><span>优先级</span><b>${priorityBadge(t.priority)}</b></div>
        <div class="detail-row"><span>来源</span><b>${esc(t.source)}</b></div>
        <div class="detail-row"><span>SLA</span><b>${fmtTime(t.sla_due_at)}</b></div>
        <div class="detail-row"><span>处理结论</span><b>${esc(t.resolution || "未处理")}</b></div>
        <div class="detail-row"><span>处理备注</span><b>${esc(t.resolution_note || "—")}</b></div>
      </div>
      ${complaintBlock}${appealBlock}${evidenceBlock}${qaBlock}
    </div>`;
  q("ticketDetailSide").innerHTML = `
    <div class="panel-head"><div><span class="kicker">ACTIONS</span><h3>处理动作</h3></div></div>
    <label class="field">处理备注 / 回滚理由<textarea class="note-box" id="ticketNote" placeholder="记录复核依据、证据核验结果或回滚理由"></textarea></label>
    <div class="detail-actions">
      <button class="btn ghost small" onclick="verifyTicket()">重新核验证据</button>
      <button class="btn ghost small" onclick="runTicketQa()">运行质检</button>
    </div>
    <div class="login-note">证据核验与质检均为规则引擎（rule-v1），结果进入工单详情和审计日志，不作为自动处罚依据。</div>
    <div class="detail-actions">
      <button class="btn ghost small" onclick="ticketAction('TRIAGED')" ${final ? "disabled" : ""}>受理</button>
      <button class="btn ghost small" onclick="ticketAction('INVESTIGATING')" ${final ? "disabled" : ""}>转调查</button>
      <button class="btn primary small" onclick="ticketResolve('maintain')" ${final ? "disabled" : ""}>维持拦截</button>
      <button class="btn danger small" onclick="ticketResolve('reject')" ${final ? "disabled" : ""}>驳回投诉</button>
      <button class="btn ghost small" onclick="ticketResolve('close')" ${final ? "disabled" : ""}>关闭工单</button>
      ${isAdmin ? `<button class="btn danger small" onclick="ticketResolve('rollback')" ${final ? "disabled" : ""}>回滚号码（管理员）</button>` : ""}
    </div>
    <div class="login-note">回滚会执行版本 +1 并进入冷却期；客服角色只能维持或驳回，管理员才能回滚。</div>
    <div class="detail-card" style="margin-top:12px"><h4>号码标记</h4>
      ${(t.marks || []).map(m => `<div class="kv"><span>${esc(m.mark_type)} · ${esc(m.origin_region)} · ${esc(m.time_window)}</span><b>${m.counted ? "计入" : "未计入"}</b></div>`).join("") || `<div class="empty">暂无标记</div>`}
    </div>
    <div class="detail-card" style="margin-top:12px"><h4>工单审计</h4>
      ${(t.audit || []).map(x => `<div class="kv"><span>${esc(x.action)} · ${esc(x.actor)}</span><b>${fmtTime(x.created_at)}</b></div>`).join("") || `<div class="empty">暂无记录</div>`}
    </div>`;
}

async function ticketAction(status) {
  const note = (q("ticketNote") && q("ticketNote").value) || "";
  try {
    await api("/tickets/" + encodeURIComponent(openTicketNo) + "/update", {
      method: "POST", body: JSON.stringify({status, note})
    });
    toast("工单已更新"); await openTicket(openTicketNo); loadOverview();
  } catch (e) { toast(e.message); }
}

async function ticketResolve(decision) {
  const note = (q("ticketNote") && q("ticketNote").value) || "";
  if (decision === "rollback" && !confirm("确认回滚该号码？版本会 +1 并进入冷却期。")) return;
  let expected_version = null;
  if (decision === "rollback") {
    const v = prompt("请输入当前版本号（用于版本冲突保护）", "1");
    if (!v) return;
    expected_version = Number(v);
  }
  try {
    await api("/tickets/" + encodeURIComponent(openTicketNo) + "/resolve", {
      method: "POST", body: JSON.stringify({decision, note, expected_version})
    });
    toast("处理完成"); await openTicket(openTicketNo); loadOverview();
  } catch (e) { toast(e.message); }
}

async function verifyTicket() {
  try {
    const d = await api("/tickets/" + encodeURIComponent(openTicketNo) + "/verify", {method: "POST"});
    toast(`证据核验：${d.item.score} 分 / ${d.item.status}`);
    await openTicket(openTicketNo);
  } catch (e) { toast(e.message); }
}

async function runTicketQa() {
  try {
    const d = await api("/qa/" + encodeURIComponent(openTicketNo) + "/run", {method: "POST"});
    toast(`质检完成：${d.item.score} 分 / ${d.item.status}`);
    await openTicket(openTicketNo);
  } catch (e) { toast(e.message); }
}

async function loadAppeals() {
  const status = q("appealStatus").value;
  const d = await api("/appeals?" + (status ? "status=" + encodeURIComponent(status) : ""));
  q("appealTable").innerHTML = d.items.map(a => `
    <tr><td class="mono">${esc(a.appeal_no)}</td><td>${esc(a.number_masked || a.number)}</td>
    <td>${esc(a.reason.slice(0, 28))}${a.reason.length > 28 ? "…" : ""}</td>
    <td>${badge(a.status)}</td><td>${fmtTime(a.created_at)}</td>
    <td><button class="btn ghost small" onclick="openAppeal(${a.appeal_id})">复核</button></td></tr>`).join("") ||
    `<tr><td colspan="6" class="empty">暂无申诉</td></tr>`;
}

async function openAppeal(id) {
  const d = await api("/appeals/" + id);
  const a = d.item, ns = a.number_state || {};
  show(q("appealDetail"));
  q("appealTitle").textContent = a.appeal_no;
  q("appealBadge").textContent = a.status_label;
  q("appealBadge").className = "product-badge " + (a.status === "APPROVED" ? "green" : a.status === "REJECTED" ? "red" : "amber");
  q("appealMain").innerHTML = `
    <div class="detail-card">
      <div class="detail-row"><span>号码</span><b>${esc(a.number)}</b></div>
      <div class="detail-row"><span>当前状态</span><b>${esc(ns.state_label)} · v${esc(ns.version)} · 独立数 ${esc(ns.independent_count)}</b></div>
      <div class="detail-row"><span>申诉理由</span><b>${esc(a.reason)}</b></div>
      <div class="detail-row"><span>证据说明</span><b>${esc(a.evidence_text || "未提供")}</b></div>
      <div class="detail-row"><span>提交时间</span><b>${fmtTime(a.created_at)}</b></div>
      <div class="detail-row"><span>复核备注</span><b>${esc(a.decision_note || "—")}</b></div>
    </div>`;
  q("appealSide").innerHTML = `
    <label class="field">复核备注<textarea class="note-box" id="appealNote" placeholder="说明复核依据"></textarea></label>
    <div class="detail-actions">
      <button class="btn primary small" onclick="appealDecision(${a.appeal_id}, 'approve')" ${["APPROVED","REJECTED"].includes(a.status) ? "disabled" : ""}>通过并回滚</button>
      <button class="btn danger small" onclick="appealDecision(${a.appeal_id}, 'reject')" ${["APPROVED","REJECTED"].includes(a.status) ? "disabled" : ""}>维持拦截</button>
    </div>
    <div class="login-note">通过后会调用号码回滚引擎：版本 +1、进入 COOLDOWN、广播节点失效。</div>`;
  q("appealSide").dataset.appealId = a.appeal_id;
}

async function appealDecision(id, action) {
  const note = (q("appealNote") && q("appealNote").value) || "";
  try {
    await api("/appeals/" + id + "/" + action, {method: "POST", body: JSON.stringify({note})});
    toast(action === "approve" ? "申诉已通过，号码已回滚" : "已维持原拦截");
    loadAppeals(); loadOverview(); hide(q("appealDetail"));
  } catch (e) { toast(e.message); }
}

async function loadIntegration() {
  const [wh, bill, deliveries] = await Promise.all([
    api("/webhooks"), api("/billing/summary"), api("/webhook-deliveries?limit=30")
  ]);
  q("webhookTable").innerHTML = (wh.items || []).map(w => `
    <tr><td><b>${esc(w.label)}</b><br><span class="hint">${esc(w.url)}</span></td>
      <td>${(w.events || []).map(e => `<span class="tag">${esc(e)}</span>`).join("")}</td>
      <td>${w.active ? "启用" : "停用"}<br><span class="hint">${esc(w.secret_masked || "")}</span></td>
      <td><button class="btn ghost small" onclick="testWebhook(${w.endpoint_id})">测试</button>
          <button class="btn danger small" onclick="deleteWebhook(${w.endpoint_id})">删除</button></td></tr>`).join("") ||
    `<tr><td colspan="4" class="empty">还没有 Webhook 订阅</td></tr>`;
  q("deliveryCount").textContent = `${(deliveries.items || []).length} 条`;
  q("deliveryTable").innerHTML = (deliveries.items || []).map(d => `
    <tr><td class="mono">${esc(d.event)}</td><td>${esc(d.label || "—")}</td>
      <td>${esc(d.status)} · ${esc(d.response_code || "ERR")}</td><td>${esc(d.attempts)}</td>
      <td>${fmtTime(d.created_at)}</td></tr>`).join("") ||
    `<tr><td colspan="5" class="empty">暂无投递记录</td></tr>`;
  const s = bill.summary || {};
  const plan = s.plan || {};
  q("billPeriod").textContent = s.period || "—";
  q("billTotal").textContent = s.total_units || 0;
  q("billAmount").textContent = "¥" + Number(s.estimated_amount || 0).toFixed(2);
  q("billPlan").textContent = `${plan.name || "基础版"} · 含 ${s.included_units || 0} 单位 · 超额 ¥${plan.overage_price || 0}/单位`;
  q("billUsage").innerHTML = Object.entries(s.usage || {}).map(([k, v]) => `
    <div class="kv"><span>${esc((s.usage_labels || {})[k] || k)}</span><b>${esc(v)} 单位</b></div>`).join("") ||
    `<div class="empty">本月暂无计量</div>`;
  q("planName").value = plan.name || "基础版";
  q("planFee").value = plan.monthly_fee || 0;
  q("planIncluded").value = plan.included_units || 1000;
  q("planOverage").value = plan.overage_price || 0.02;
  q("invoiceTable").innerHTML = (s.invoices || []).map(inv => `
    <tr><td class="mono">${esc(inv.invoice_no)}</td><td>¥${Number(inv.amount || 0).toFixed(2)}</td>
      <td>${esc(inv.status)}</td><td>${inv.status === "PAID" ? "已支付" : `<button class="btn ghost small" onclick="payInvoice(${inv.invoice_id})">标记已支付</button>`}</td></tr>`).join("") ||
    `<tr><td colspan="4" class="empty">本月还没有账单</td></tr>`;
}

async function createWebhook() {
  const events = q("whEvents").value.split(",").map(x => x.trim()).filter(Boolean);
  if (!q("whUrl").value.trim().startsWith("http")) { toast("请填写 http/https 回调 URL"); return; }
  try {
    const d = await api("/webhooks", {method: "POST", body: JSON.stringify({
      label: q("whLabel").value.trim() || "客服系统回调", url: q("whUrl").value.trim(),
      events, secret: q("whSecret").value.trim(), active: true
    })});
    q("webhookSecretBox").innerHTML = `<b>Webhook 已创建；secret 只显示这一次</b><br><span class="ticket" style="font-size:13px;word-break:break-all">${esc(d.item.secret)}</span><br>请在接收端用它校验 <b>X-CCIS-Signature</b>（sha256=HMAC(secret, body)）。`;
    show(q("webhookSecretBox"));
    toast("Webhook 已创建"); loadIntegration();
  } catch (e) { toast(e.message); }
}

async function testWebhook(id) {
  try {
    const d = await api("/webhooks/" + id + "/test", {method: "POST"});
    toast(d.success ? "测试投递成功" : "测试投递失败，请查看投递日志");
    loadIntegration();
  } catch (e) { toast(e.message); }
}

async function deleteWebhook(id) {
  if (!confirm("确认删除这个 Webhook 订阅？")) return;
  try { await api("/webhooks/" + id, {method: "DELETE"}); toast("已删除"); loadIntegration(); }
  catch (e) { toast(e.message); }
}

async function dispatchWebhooks() {
  try {
    const d = await api("/webhooks/dispatch", {method: "POST"});
    toast(`投递完成：成功 ${d.success}，失败 ${d.failed}`);
    loadIntegration();
  } catch (e) { toast(e.message); }
}

async function savePlan() {
  try {
    await api("/billing/plan", {method: "PUT", body: JSON.stringify({
      name: q("planName").value.trim() || "基础版",
      monthly_fee: Number(q("planFee").value || 0),
      included_units: Number(q("planIncluded").value || 0),
      overage_price: Number(q("planOverage").value || 0)
    })});
    toast("套餐已保存"); loadIntegration();
  } catch (e) { toast(e.message); }
}

async function generateInvoice() {
  try {
    const d = await api("/billing/invoices/generate", {method: "POST"});
    toast(d.created ? `已生成账单 ${d.invoice.invoice_no}` : `本月账单已存在：${d.invoice.invoice_no}`);
    loadIntegration();
  } catch (e) { toast(e.message); }
}

async function payInvoice(id) {
  try { await api("/billing/invoices/" + id + "/pay", {method: "POST"}); toast("已标记支付"); loadIntegration(); }
  catch (e) { toast(e.message); }
}

async function loadQa() {
  const d = await api("/qa?limit=80");
  q("qaTable").innerHTML = (d.items || []).map(r => `
    <tr><td class="mono">${esc(r.ticket_no)}</td><td>${scorePill(r.score, r.status)}</td>
      <td>${esc(r.status)}</td><td>${(r.flags || []).map(f => `<span class="tag">${esc(f)}</span>`).join("") || "—"}</td>
      <td>${fmtTime(r.updated_at)}</td>
      <td><button class="btn ghost small" onclick="runQaByTicket('${esc(r.ticket_no)}')">重跑</button></td></tr>`).join("") ||
    `<tr><td colspan="6" class="empty">还没有质检记录</td></tr>`;
}

async function runQaByTicket(ticketNo) {
  try {
    const d = await api("/qa/" + encodeURIComponent(ticketNo) + "/run", {method: "POST"});
    toast(`质检完成：${d.item.score} 分 / ${d.item.status}`); loadQa();
  } catch (e) { toast(e.message); }
}

async function loadSettings() {
  const d = await api("/settings");
  const s = d.settings;
  q("setGlobal").value = s.global_mode;
  q("setSla").value = s.sla_minutes;
  q("setRate").value = s.complaint_rate_limit;
  q("setRetention").value = s.retention_days;
  q("setWhitelist").value = (s.whitelist || []).join(",");
  q("setSegment").value = (s.segment_allow || []).join(",");
  q("setAuto").checked = !!s.auto_assign;
  q("setEvidence").checked = !!s.evidence_required;
  let keys = {items: []};
  if (currentUser && currentUser.role === "admin") {
    try { keys = await api("/api-keys"); } catch (e) {}
  }
  q("apiKeyList").innerHTML = (keys.items || []).map(k => `
    <div class="kv"><span>${esc(k.label)} · ${esc(k.role)}</span><b>${k.active ? "启用" : "停用"} · ${k.last_used_at ? fmtTime(k.last_used_at) : "未使用"}</b></div>`
  ).join("") || `<div class="empty">暂无 API Key</div>`;
}

async function saveSettings() {
  const split = v => v.split(",").map(x => x.trim()).filter(Boolean);
  const body = {
    global_mode: q("setGlobal").value,
    sla_minutes: Number(q("setSla").value),
    complaint_rate_limit: Number(q("setRate").value),
    retention_days: Number(q("setRetention").value),
    whitelist: split(q("setWhitelist").value),
    segment_allow: split(q("setSegment").value),
    auto_assign: q("setAuto").checked,
    evidence_required: q("setEvidence").checked,
  };
  try { await api("/settings", {method: "PUT", body: JSON.stringify(body)}); toast("策略已保存"); loadSettings(); }
  catch (e) { toast(e.message); }
}

async function newApiKey() {
  const label = prompt("给这个 API Key 起一个名字", "客服系统");
  if (!label) return;
  try {
    const d = await api("/api-keys?label=" + encodeURIComponent(label) + "&role=cs", {method: "POST"});
    q("newKeyBox").innerHTML = `<b>新 API Key（只显示一次）</b><br><span class="ticket" style="font-size:13px;word-break:break-all">${esc(d.api_key)}</span><br>${esc(d.warning)}`;
    show(q("newKeyBox")); loadSettings();
  } catch (e) { toast(e.message); }
}

async function loadAudit() {
  const qv = q("auditSearch").value.trim();
  const d = await api("/audit?" + (qv ? "q=" + encodeURIComponent(qv) : ""));
  q("auditTable").innerHTML = d.items.map(a => `
    <tr><td>${fmtTime(a.created_at)}</td><td>${esc(a.actor)}<br><span class="hint">${esc(a.actor_role)}</span></td>
    <td class="mono">${esc(a.action)}</td><td>${esc(a.target || "—")}</td>
    <td>${esc(JSON.stringify(a.detail || {}).slice(0, 110))}</td></tr>`).join("") ||
    `<tr><td colspan="5" class="empty">暂无审计记录</td></tr>`;
}

async function nodeAudit() {
  try { const d = await api("/node/audit", {method: "POST"}); toast(`审计完成，清除 ${d.removed.length} 条落后规则`); loadOverview(); }
  catch (e) { toast(e.message); }
}

document.addEventListener("DOMContentLoaded", () => {
  q("btnLogin").onclick = login;
  q("loginPass").addEventListener("keydown", e => { if (e.key === "Enter") login(); });
  q("btnFillDemo").onclick = () => { q("loginUser").value = "admin"; q("loginPass").focus(); };
  q("btnLogout").onclick = logout;
  q("btnRefresh").onclick = refreshAll;
  q("btnNodeAudit").onclick = nodeAudit;
  q("btnTicketSearch").onclick = loadTickets;
  q("ticketStatus").onchange = loadTickets;
  q("btnAppealSearch").onclick = loadAppeals;
  q("appealStatus").onchange = loadAppeals;
  q("btnSaveSettings").onclick = saveSettings;
  q("btnReloadSettings").onclick = loadSettings;
  q("btnNewKey").onclick = newApiKey;
  q("btnCreateWebhook").onclick = createWebhook;
  q("btnDispatchWebhook").onclick = dispatchWebhooks;
  q("btnSavePlan").onclick = savePlan;
  q("btnInvoice").onclick = generateInvoice;
  q("btnReloadQa").onclick = loadQa;
  q("btnAuditSearch").onclick = loadAudit;
  document.querySelectorAll(".product-tab").forEach(b => b.onclick = () => switchTab(b.dataset.tab));
  restore();
});
