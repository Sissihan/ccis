/* 置信铃盾 CCIS 手机端投诉 / 申诉 */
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
async function request(path, options = {}) {
  const headers = Object.assign({"Content-Type": "application/json"}, options.headers || {});
  const res = await fetch("api" + path, Object.assign({}, options, {headers}));
  let body = null;
  try { body = await res.json(); } catch (e) {}
  if (!res.ok) {
    const d = (body && body.detail) || body || {};
    throw new Error(d.message || d.code || `请求失败（${res.status}）`);
  }
  return body;
}
function showError(el, msg) { el.textContent = msg; show(el); }

async function loadConfig() {
  try {
    const d = await request("/public/config");
    q("cCategory").innerHTML = (d.categories || []).map(c => `<option value="${esc(c.value)}">${esc(c.label)}</option>`).join("");
    if (d.evidence_required) q("cEvidence").placeholder = "本平台要求填写证据说明。";
  } catch (e) {
    q("cCategory").innerHTML = `<option value="fraud">诈骗</option><option value="sales">推销</option><option value="one_ring">响一声</option><option value="harassment">骚扰</option><option value="other">其他</option>`;
  }
}

function switchTab(tab) {
  document.querySelectorAll(".mobile-tab").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  ["complaint", "appeal", "status"].forEach(t => {
    const el = q("page-" + t); if (el) el.classList.toggle("product-hide", t !== tab);
  });
}

async function submitComplaint() {
  hide(q("complaintError")); hide(q("complaintResult"));
  const body = {
    number: q("cNumber").value.trim(),
    category: q("cCategory").value,
    description: q("cDesc").value.trim(),
    evidence_text: q("cEvidence").value.trim(),
    contact: q("cContact").value.trim(),
    consent: q("cConsent").checked,
  };
  if (!body.number || !body.description) { showError(q("complaintError"), "请填写被投诉号码和投诉描述"); return; }
  if (!body.consent) { showError(q("complaintError"), "请先勾选隐私与处理告知"); return; }
  try {
    const d = await request("/complaints", {method: "POST", body: JSON.stringify(body)});
    q("complaintResult").innerHTML = `<b>投诉已提交</b><span class="ticket">${esc(d.ticket_no)}</span>请保存工单号，可在“进度查询”中查看。当前状态：${esc(d.status_label)}；SLA 截止：${fmtTime(d.sla_due_at)}。`;
    show(q("complaintResult"));
    toast("投诉已提交");
  } catch (e) { showError(q("complaintError"), e.message); }
}

async function submitAppeal() {
  hide(q("appealError")); hide(q("appealResult"));
  const body = {
    number: q("aNumber").value.trim(),
    reason: q("aReason").value.trim(),
    evidence_text: q("aEvidence").value.trim(),
    contact: q("aContact").value.trim(),
    consent: q("aConsent").checked,
  };
  if (!body.number || !body.reason) { showError(q("appealError"), "请填写号码和申诉理由"); return; }
  if (!body.consent) { showError(q("appealError"), "请先确认持有人身份与处理授权"); return; }
  try {
    const d = await request("/appeals", {method: "POST", body: JSON.stringify(body)});
    q("appealResult").innerHTML = `<b>申诉已提交，等待复核</b><span class="ticket">${esc(d.appeal_no)}</span>关联工单：${esc(d.ticket_no)}；当前状态：${esc(d.status_label)}。复核结果可在“进度查询”中查看。`;
    show(q("appealResult"));
    toast("申诉已提交");
  } catch (e) { showError(q("appealError"), e.message); }
}

async function queryStatus() {
  hide(q("queryError")); hide(q("queryResult"));
  const no = q("qNo").value.trim();
  if (!no) { showError(q("queryError"), "请输入工单号或申诉编号"); return; }
  const type = q("qType").value;
  try {
    const path = type === "complaint" ? "/complaints/" + encodeURIComponent(no) : "/appeals/" + encodeURIComponent(no);
    const d = await request(path);
    let rows = "";
    if (type === "complaint") {
      rows = `
        <div class="kv"><span>工单号</span><b>${esc(d.ticket_no)}</b></div>
        <div class="kv"><span>号码</span><b>${esc(d.number_masked)}</b></div>
        <div class="kv"><span>类型</span><b>${esc(d.category_label)}</b></div>
        <div class="kv"><span>状态</span><b>${esc(d.status_label)}</b></div>
        <div class="kv"><span>提交时间</span><b>${fmtTime(d.created_at)}</b></div>
        <div class="kv"><span>SLA 截止</span><b>${fmtTime(d.sla_due_at)}</b></div>`;
    } else {
      rows = `
        <div class="kv"><span>申诉编号</span><b>${esc(d.appeal_no)}</b></div>
        <div class="kv"><span>号码</span><b>${esc(d.number_masked)}</b></div>
        <div class="kv"><span>状态</span><b>${esc(d.status_label)}</b></div>
        <div class="kv"><span>提交时间</span><b>${fmtTime(d.created_at)}</b></div>
        <div class="kv"><span>复核备注</span><b>${esc(d.decision_note || "—")}</b></div>`;
    }
    q("queryResult").innerHTML = `<div class="panel-head"><div><span class="kicker">RESULT</span><h3>处理进度</h3></div></div>${rows}`;
    show(q("queryResult"));
  } catch (e) { showError(q("queryError"), e.message); }
}

document.addEventListener("DOMContentLoaded", () => {
  loadConfig();
  document.querySelectorAll(".mobile-tab").forEach(b => b.onclick = () => switchTab(b.dataset.tab));
  q("btnComplaint").onclick = submitComplaint;
  q("btnAppeal").onclick = submitAppeal;
  q("btnQuery").onclick = queryStatus;
});
