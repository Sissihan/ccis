/* 置信铃盾 CCIS 客服工作台：openapi/v1 + X-API-Key */
const KEY_STORE = "ccis_cs_api_key";
let currentTicket = "";

function q(id) { return document.getElementById(id); }
function show(el) { el && el.classList.remove("product-hide"); }
function hide(el) { el && el.classList.add("product-hide"); }
function esc(v) {
  return String(v == null ? "" : v).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}
function fmtTime(ts) { return ts ? new Date(ts * 1000).toLocaleString("zh-CN", {hour12: false}) : "—"; }
function badge(status) {
  const s = String(status || "").toLowerCase();
  const label = {new:"待受理",open:"待受理",triaged:"已受理",investigating:"调查中",resolved:"已处理",rejected:"已驳回",closed:"已关闭"}[s] || status;
  return `<span class="badge ${s}">${esc(label)}</span>`;
}
function priorityBadge(p) { return `<span class="badge priority-${esc(p)}">${p === 1 ? "高" : p === 3 ? "低" : "中"}</span>`; }
function toast(msg) {
  const el = q("toast"); el.textContent = msg; el.classList.add("show");
  clearTimeout(window.__toast); window.__toast = setTimeout(() => el.classList.remove("show"), 2600);
}
function key() { return sessionStorage.getItem(KEY_STORE) || ""; }

async function request(path, options = {}) {
  const headers = Object.assign({"X-API-Key": key()}, options.headers || {});
  if (options.body) headers["Content-Type"] = "application/json";
  const res = await fetch("openapi/v1" + path, Object.assign({}, options, {headers}));
  let body = null;
  try { body = await res.json(); } catch (e) {}
  if (!res.ok) {
    const d = (body && body.detail) || body || {};
    throw new Error(d.message || d.code || `请求失败（${res.status}）`);
  }
  return body;
}

async function connect() {
  const k = q("apiKey").value.trim();
  if (!k) { showError("请输入 API Key"); return; }
  sessionStorage.setItem(KEY_STORE, k);
  try {
    const h = await request("/health");
    q("csWho").textContent = `API：${h.service} ${h.version} · 当前 Key 角色由服务端校验`;
    show(q("workView")); hide(q("keyView"));
    await loadTickets();
    toast("客服 API 已连接");
  } catch (e) { sessionStorage.removeItem(KEY_STORE); showError(e.message); }
}
function showError(msg) { const el = q("keyError"); el.textContent = msg; show(el); }

async function loadTickets() {
  const status = q("csStatus").value;
  const d = await request("/tickets?" + (status ? "status=" + encodeURIComponent(status) : ""));
  q("csCount").textContent = `${d.items.length} 条`;
  q("csTable").innerHTML = d.items.map(t => `
    <tr onclick="openTicket('${esc(t.ticket_no)}')">
      <td class="mono">${esc(t.ticket_no)}</td><td>${esc(t.number_masked || t.number)}</td>
      <td>${esc(t.category_label || "申诉")}</td><td>${priorityBadge(t.priority)}</td>
      <td>${badge(t.status)}</td><td>${fmtTime(t.created_at)}</td>
    </tr>`).join("") || `<tr><td colspan="6" class="empty">暂无工单</td></tr>`;
}

async function openTicket(no) {
  currentTicket = no;
  const d = await request("/tickets/" + encodeURIComponent(no));
  const t = d.item, c = t.complaint || {}, a = t.appeal || {}, ns = t.number_state || {};
  show(q("csDetail"));
  q("csTitle").textContent = t.ticket_no;
  q("csBadge").textContent = t.status_label;
  q("csBadge").className = "product-badge " + (t.status === "RESOLVED" ? "green" : t.status === "REJECTED" ? "red" : "amber");
  q("csMain").innerHTML = `
    <div class="detail-card">
      <div class="detail-row"><span>号码</span><b>${esc(t.number)}</b></div>
      <div class="detail-row"><span>号码状态</span><b>${esc(ns.state_label)} · v${esc(ns.version)} · 独立数 ${esc(ns.independent_count)}</b></div>
      <div class="detail-row"><span>优先级</span><b>${priorityBadge(t.priority)}</b></div>
      <div class="detail-row"><span>来源</span><b>${esc(t.source)}</b></div>
      <div class="detail-row"><span>SLA</span><b>${fmtTime(t.sla_due_at)}</b></div>
      ${c.complaint_id ? `<div class="detail-row"><span>投诉描述</span><b>${esc(c.description)}</b></div>
        <div class="detail-row"><span>证据说明</span><b>${esc(c.evidence_text || "未提供")}</b></div>
        <div class="detail-row"><span>联系方式</span><b>${esc(c.contact_masked || "未提供（脱敏）")}</b></div>` : ""}
      ${a.appeal_id ? `<div class="detail-row"><span>申诉理由</span><b>${esc(a.reason)}</b></div>` : ""}
      <div class="detail-row"><span>处理结论</span><b>${esc(t.resolution || "未处理")}</b></div>
      <div class="detail-row"><span>处理备注</span><b>${esc(t.resolution_note || "—")}</b></div>
    </div>`;
  const final = ["RESOLVED", "REJECTED", "CLOSED"].includes(t.status);
  q("csSide").innerHTML = `
    <label class="field">处理备注<textarea class="note-box" id="csNote" placeholder="记录核验结论"></textarea></label>
    <div class="detail-actions">
      <button class="btn ghost small" onclick="updateStatus('TRIAGED')" ${final ? "disabled" : ""}>受理</button>
      <button class="btn ghost small" onclick="updateStatus('INVESTIGATING')" ${final ? "disabled" : ""}>转调查</button>
      <button class="btn primary small" onclick="resolveTicket('maintain')" ${final ? "disabled" : ""}>维持拦截</button>
      <button class="btn danger small" onclick="resolveTicket('reject')" ${final ? "disabled" : ""}>驳回投诉</button>
      <button class="btn ghost small" onclick="resolveTicket('close')" ${final ? "disabled" : ""}>关闭工单</button>
    </div>
    <div class="login-note">客服角色不提供号码回滚按钮；回滚需管理员会话或 admin 角色 API Key，并带 expected_version。</div>`;
}

function note() { return (q("csNote") && q("csNote").value) || ""; }
async function updateStatus(status) {
  try { await request("/tickets/" + encodeURIComponent(currentTicket) + "/update", {method: "POST", body: JSON.stringify({status, note: note()})}); toast("工单已更新"); await openTicket(currentTicket); await loadTickets(); }
  catch (e) { toast(e.message); }
}
async function resolveTicket(decision) {
  try { await request("/tickets/" + encodeURIComponent(currentTicket) + "/resolve", {method: "POST", body: JSON.stringify({decision, note: note()})}); toast("处理完成"); await openTicket(currentTicket); await loadTickets(); }
  catch (e) { toast(e.message); }
}

document.addEventListener("DOMContentLoaded", () => {
  q("btnConnect").onclick = connect;
  q("btnClearKey").onclick = () => { sessionStorage.removeItem(KEY_STORE); q("apiKey").value = ""; show(q("keyView")); hide(q("workView")); };
  q("btnDisconnect").onclick = () => { sessionStorage.removeItem(KEY_STORE); show(q("keyView")); hide(q("workView")); };
  q("btnCsSearch").onclick = loadTickets;
  q("csStatus").onchange = loadTickets;
  const existing = key();
  if (existing) { q("apiKey").value = existing; connect(); }
});
