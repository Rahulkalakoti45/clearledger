// ClearLedger workbench. Plain JS, no build step.
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const rs = (n) => "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const pct = (x) => Math.round(x * 100) + "%";

let state = null;
const seen = new Set();
const shown = {};

function tween(sel, target, fmt) {
  const el = $(sel), from = shown[sel] ?? 0;
  shown[sel] = target;
  if (from === target) { el.textContent = fmt(target); return; }
  const kpi = el.closest(".kpi");
  kpi.classList.remove("bump"); void kpi.offsetWidth; kpi.classList.add("bump");
  const t0 = performance.now(), dur = 700;
  (function tick(now) {
    const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    el.textContent = fmt(from + (target - from) * e);
    if (k < 1) requestAnimationFrame(tick);
  })(t0);
}
let selected = null;
let filter = "all";

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
  return res.json();
}

function busy(on) {
  for (const id of ["#btn-next", "#btn-ff", "#btn-reset"]) $(id).disabled = on;
}

async function refresh() {
  state = await api("/api/state");
  $("#chip-memory").textContent = "memory: " + state.memory;
  $("#chip-memory").classList.toggle("on", state.memory === "hindsight");
  $("#chip-llm").textContent = "reader: " + (state.llm || "deterministic parser");
  $("#chip-date").textContent = "day " + dayNumber(state.today) + " · " + (state.today || "not started");
  tween("#k-processed", state.processed, (v) => `${Math.round(v)} / ${state.total}`);
  tween("#k-exceptions", state.exceptions, (v) => Math.round(v));
  tween("#k-auto", state.automation_rate, pct);
  tween("#k-recent", state.recent_automation_rate, pct);
  tween("#k-review", state.needs_review, (v) => Math.round(v));
  $("#sel-memory").value = state.memory;
  renderInbox();
  if (!$("#ask-vendor").options.length) {
    $("#ask-vendor").innerHTML = state.vendors.map((v) => `<option value="${v.id}">${esc(v.name)}</option>`).join("");
  }
}

function dayNumber(iso) {
  if (!iso) return 0;
  return Math.round((new Date(iso) - new Date(state.start)) / 86400000) + 1;
}

function renderInbox() {
  const cases = state.cases.filter((c) => filter === "all" || c.status === filter);
  $("#inbox-count").textContent = `${cases.length} shown`;
  if (!state.cases.length) {
    $("#inbox").innerHTML = `<li class="inbox-empty">182 invoices are waiting in the mailroom.<br />Press <b>Next invoice</b> to start.</li>`;
    return;
  }
  $("#inbox").innerHTML = cases.map((c) => `
    <li data-id="${esc(c.invoice_id)}" class="${c.invoice_id === selected ? "sel" : ""} ${seen.has(c.invoice_id) ? "" : "new"}">
      <div class="row1"><b>${esc(c.vendor)}</b><span class="pill ${c.status}">${label(c.status)}</span></div>
      <div class="row2"><span>${esc(c.invoice_number)} · ${c.date}</span><span>${rs(c.total)}</span></div>
    </li>`).join("");
  for (const li of document.querySelectorAll("#inbox li")) li.onclick = () => openCase(li.dataset.id);
  cases.forEach((c) => seen.add(c.invoice_id));
}

const label = (s) => ({ STRAIGHT_THROUGH: "clean", AUTO_RESOLVED: "agent", NEEDS_REVIEW: "review", RESOLVED: "done" }[s] || s);

async function openCase(id) {
  selected = id;
  renderInbox();
  const c = await api(`/api/cases/${encodeURIComponent(id)}`);
  $("#case").innerHTML = caseHtml(c);
  wireCase(c);
}

function caseHtml(c) {
  const lines = c.lines.map((l) => `
    <tr><td>${esc(l.description)}<div class="muted">${esc(l.sku)} · HSN ${esc(l.hsn)}</div></td>
      <td class="num ${l.qty > l.received ? "bad" : ""}">${l.qty}</td><td class="num">${l.received}</td>
      <td class="num ${l.po_price && l.unit_price > l.po_price + 0.005 ? "bad" : ""}">${l.unit_price.toFixed(2)}</td>
      <td class="num">${l.po_price?.toFixed(2) ?? "–"}</td><td class="num">${l.gst_rate}%</td>
      <td class="num">${rs(l.amount)}</td></tr>`).join("");
  const exc = c.exception_cases.length
    ? c.exception_cases.map((e) => exceptionHtml(c, e)).join("")
    : `<div class="exc"><div class="verdict AUTO_RESOLVED"><b>Clean three-way match: goes straight to payment release.</b></div></div>`;
  return `
    <div class="case-head">
      <div><h2>${esc(c.vendor)}</h2>
        <div class="meta">Invoice ${esc(c.invoice_number)} · ${c.date} · ${esc(c.po_number)} · GSTIN ${esc(c.gstin)} · contract v${c.contract_version}
        · read by <b>${esc(c.read_by)}</b></div></div>
      <div><div class="total">${rs(c.total)}</div><div class="muted">freight ${rs(c.freight)} · GST ${rs(c.tax)}</div></div>
    </div>
    <table><thead><tr><th>Item</th><th class="num">Billed qty</th><th class="num">Received</th><th class="num">Rate</th><th class="num">PO rate</th><th class="num">GST</th><th class="num">Amount</th></tr></thead>
      <tbody>${lines}</tbody></table>
    <details><summary class="muted">Show the document as received</summary><pre class="doc">${esc(c.document_text)}</pre></details>
    ${exc}`;
}

function exceptionHtml(c, e) {
  const d = e.decision;
  const done = e.final !== null;
  const byAgent = e.resolved_by === "ClearLedger agent";
  const verdictClass = byAgent ? "AUTO_RESOLVED" : done ? "DONE" : "ESCALATED";
  const cited = e.precedents.filter((p) => !p.stale && p.weight > 0.05).length;
  const verdictText = byAgent
    ? `Resolved by the agent: ${e.final}${cited ? `<span class="mem-badge">✦ from ${cited} memories</span>` : ""}`
    : done ? `Resolved by ${esc(e.resolved_by)}: ${e.final}`
    : d.recommended ? `Needs you · agent suggests ${d.recommended}`
    : d.flags.includes("STALE_PRECEDENTS") ? "Needs you · the old precedents no longer apply"
    : d.flags.includes("MEMORY_DOWN") ? "Needs you · memory is unavailable"
    : "Needs you · nothing like this in memory yet";
  const prec = e.precedents.length ? `
    <h3>Precedents recalled from Hindsight</h3>
    <table><thead><tr><th>Date</th><th>Invoice</th><th>Decided by</th><th>Outcome</th><th class="num">Variance</th><th>Weight</th></tr></thead><tbody>
    ${e.precedents.map((p) => `
      <tr class="${p.stale ? "stale" : ""}" title="${esc(p.note)}">
        <td>${p.decided_on}</td><td>${esc(p.invoice_number)}</td><td>${esc(p.decided_by)}</td><td>${p.resolution}</td>
        <td class="num">${p.variance_pct.toFixed(2)}%</td>
        <td class="why">${p.stale ? esc(p.stale_reason) : `<span class="wbar" style="width:${Math.max(4, p.weight * 70)}px"></span> ${p.weight.toFixed(2)}`}</td>
      </tr>`).join("")}</tbody></table>` : `<h3>Precedents</h3><p class="muted">None yet. This is the first time this vendor has had this kind of exception.</p>`;
  const beliefs = e.beliefs.length ? `<h3>What Hindsight has consolidated about this vendor</h3>${e.beliefs.map((b) => `<div class="belief">${esc(b)}</div>`).join("")}` : "";
  const suggestion = d.recommended || "DISPUTE";
  const form = `
    <div class="decide" data-type="${e.type}">
      <textarea rows="2" placeholder="Why? The reason is stored and becomes the next precedent.">${esc(done ? e.note : "")}</textarea>
      <div class="btns">${["APPROVE", "HOLD", "DISPUTE", "BLOCK"].map((r) =>
        `<button data-res="${r}" class="${r === suggestion && !done ? "sugg" : ""}">${r[0] + r.slice(1).toLowerCase()}</button>`).join("")}</div>
    </div>`;
  return `
    <div class="exc">
      <div class="exc-top"><span class="exc-type">${e.type}</span><span>${esc(e.summary)}</span>
        <span class="muted" style="margin-left:auto">${rs(e.amount_at_risk)} at risk</span></div>
      <div class="verdict ${verdictClass}"><b>${verdictText}</b>
        <span title="confidence">confidence ${pct(d.confidence)} <div class="conf"><div style="width:${pct(d.confidence)}"></div></div></span></div>
      <div class="exc-body">
        <ul class="reasons">${d.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
        <div class="flags">${d.flags.map((f) => `<span class="flag ${f}">${f.replaceAll("_", " ")}</span>`).join("")}</div>
        ${e.memory_error ? `<p class="flag">${esc(e.memory_error)}</p>` : ""}
        ${done ? `<p class="resolved-note"><b>Stored reason:</b> ${esc(e.note)}</p>` : ""}
        ${prec}${beliefs}
        ${done ? `<details><summary class="muted">Override this decision (replaces the memory)</summary>${form}</details>` : form}
      </div>
    </div>`;
}

function wireCase(c) {
  for (const box of document.querySelectorAll(".decide")) {
    for (const btn of box.querySelectorAll("button")) {
      btn.onclick = async () => {
        const note = box.querySelector("textarea").value.trim() || `${btn.dataset.res} per AP review`;
        busy(true);
        try {
          await api(`/api/cases/${encodeURIComponent(c.invoice_id)}/resolve`, {
            exception_type: box.dataset.type, resolution: btn.dataset.res, note,
          });
          await refresh();
          await openCase(c.invoice_id);
        } catch (err) { alert(err.message); } finally { busy(false); }
      };
    }
  }
}

async function step(count, autopilot) {
  busy(true);
  const bar = $("#progress");
  bar.classList.remove("hidden");
  try {
    let done = 0, last = null;
    while (done < count) {
      const chunk = Math.min(autopilot ? 4 : count, count - done);
      const res = await api("/api/step", { count: chunk, autopilot });
      if (!res.processed.length) break;
      done += res.processed.length;
      last = res.processed[res.processed.length - 1];
      bar.firstElementChild.style.width = pct(done / count);
      if (autopilot) await refresh();
      if (!autopilot) break;
    }
    await refresh();
    if (last) await openCase(last.invoice_id);
  } catch (err) { alert(err.message); } finally { busy(false); bar.classList.add("hidden"); }
}

async function renderEval() {
  const reports = await api("/api/eval");
  if (!reports.length) { $("#eval").innerHTML = `<p class="muted">Run <code>clearledger eval</code> to generate the replay results.</p>`; return; }
  const colors = { stateless: "#5b6b69", "naive-memory": "#fbbf24", clearledger: "#34d399" };
  const W = 300, H = 150, n = Math.max(...reports.map((r) => r.weeks.length));
  const x = (i) => 28 + (W - 36) * (i / Math.max(n - 1, 1));
  const y = (v) => 10 + (H - 30) * (1 - v);
  const lines = reports.map((r) => `<polyline fill="none" stroke="${colors[r.mode]}" stroke-width="2.4" points="${r.weeks.map((w, i) => `${x(i)},${y(w.automation_rate)}`).join(" ")}"/>`).join("");
  const grid = [0, 0.5, 1].map((t) => `<line x1="28" x2="${W - 8}" y1="${y(t)}" y2="${y(t)}" stroke="#1f2a31"/><text x="2" y="${y(t) + 4}" font-size="9" fill="#888">${pct(t)}</text>`).join("");
  $("#eval").innerHTML = `
    <svg viewBox="0 0 ${W} ${H}">${grid}${lines}<text x="28" y="${H - 4}" font-size="9" fill="#888">week 1</text><text x="${W - 40}" y="${H - 4}" font-size="9" fill="#888">week ${n}</text></svg>
    <table><thead><tr><th>Agent</th><th class="num">Auto</th><th class="num">Accuracy</th><th class="num">Wrongly paid</th></tr></thead><tbody>
    ${reports.map((r) => `<tr><td><span class="wbar" style="width:10px;background:${colors[r.mode]}"></span> ${r.mode}</td><td class="num">${pct(r.automation_rate)}</td><td class="num">${(r.auto_accuracy * 100).toFixed(1)}%</td><td class="num">${rs(r.wrong_approved_rupees)}</td></tr>`).join("")}
    </tbody></table>
    <p class="muted">Same 90 days of invoices. Naive memory copies the majority and gets caught by a contract change and by price creep. ClearLedger notices both.</p>`;
}

$("#btn-next").onclick = () => step(1, false);
$("#btn-ff").onclick = () => step(28, true);
$("#btn-reset").onclick = async () => {
  if (!confirm(`Start over with "${$("#sel-memory").value}" memory? This wipes the memory bank.`)) return;
  busy(true);
  try { await api("/api/reset", { memory: $("#sel-memory").value }); location.reload(); }
  catch (err) { alert(err.message); } finally { busy(false); }
};
$("#btn-ask").onclick = async () => {
  $("#ask-a").textContent = "Thinking with Hindsight reflect…";
  $("#ask-a").classList.add("thinking");
  try {
    const r = await api("/api/ask", { question: $("#ask-q").value, vendor_id: $("#ask-vendor").value });
    $("#ask-a").textContent = r.answer;
  } catch (err) { $("#ask-a").textContent = err.message; }
  $("#ask-a").classList.remove("thinking");
};
for (const b of document.querySelectorAll(".filters button")) {
  b.onclick = () => {
    filter = b.dataset.filter;
    document.querySelectorAll(".filters button").forEach((x) => x.classList.toggle("on", x === b));
    renderInbox();
  };
}

refresh().catch((err) => alert("Could not reach the API: " + err.message));
if ($("#empty-helix")) MemoryHelix($("#empty-helix"), { centerX: 0.78, centerY: 0.5, scale: 1.05, particles: 1300, interactive: false });
renderEval();
