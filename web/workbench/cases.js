// The workbench state, the inbox and the open case.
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

function busy(on) {
  for (const id of ["#btn-next", "#btn-ff", "#btn-reset", "#btn-upload", "#btn-story"]) $(id).disabled = on;
}

function renderBand(band) {
  const chip = $("#chip-band");
  chip.hidden = !band;
  if (!band) return;
  const ok = band.status === "connected";
  const open = band.open.length;
  chip.textContent = ok ? (open ? `Band · ${open} waiting` : "Band · connected") : band.status === "starting" ? "Band · connecting" : "Band · offline";
  chip.classList.toggle("on", ok);
  chip.title = ok
    ? `Escalations go to "${band.room}" in Band for ${band.human || "your team"}. Reply there with @${band.agent} approve #N <reason>. Sent ${band.sent}, learned ${band.learned}.`
    : `Band: ${band.error || "starting"}. Escalations stay in the workbench.`;
}

async function refresh() {
  state = await api("/api/state");
  const mem = { hindsight: "Hindsight", local: "Offline memory", none: "No memory" }[state.memory] || state.memory;
  $("#chip-status").textContent = state.today ? `${mem} · day ${dayNumber(state.today)}` : `${mem} · not started`;
  $("#chip-status").classList.toggle("on", state.memory === "hindsight");
  $("#chip-status").title = `Memory: ${state.memory} · reader: ${state.llm || "deterministic parser"}` + (state.today ? ` · ${state.today}` : "");
  renderBand(state.band);
  tween("#k-processed", state.processed, (v) => `${Math.round(v)} / ${state.total}`);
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
    <li tabindex="0" role="button" data-id="${esc(c.invoice_id)}" class="${c.invoice_id === selected ? "sel" : ""} ${seen.has(c.invoice_id) ? "" : "new"}">
      <div class="row1"><b>${esc(c.vendor)}</b><span class="pill ${c.status}">${label(c.status)}</span></div>
      <div class="row2"><span>${esc(c.invoice_number)} · ${c.date}</span><span>${rs(c.total)}</span></div>
    </li>`).join("");
  for (const li of document.querySelectorAll("#inbox li")) {
    li.onclick = () => openCase(li.dataset.id);
    li.onkeydown = (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); li.click(); } };
  }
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

// The outcome of the whole invoice: its most serious decision. Nothing until all are made.
function stampOf(c) {
  const finals = c.exception_cases.map((e) => e.final);
  if (finals.includes(null)) return "";
  const [word, look] = finals.includes("BLOCK") ? ["Blocked", "bad"] : finals.includes("DISPUTE") ? ["Disputed", "bad"]
    : finals.includes("HOLD") ? ["On hold", "wait"] : ["Approved", "good"];
  return `<span class="stamp ${look} lands">${word}</span>`;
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
      <div><h2><a href="#" class="to-dossier" data-vendor="${esc(c.vendor_id)}" title="Open vendor dossier">${esc(c.vendor)}</a></h2>
        <div class="meta">${esc(c.invoice_number)} · ${c.date} · ${esc(c.po_number)}</div></div>
      <div class="stamped"><div class="total">${rs(c.total)}</div>${stampOf(c)}</div>
    </div>
    <details class="lines"><summary class="muted">${c.lines.length} line item${c.lines.length > 1 ? "s" : ""} · freight ${rs(c.freight)} · GST ${rs(c.tax)} · contract v${c.contract_version} · GSTIN ${esc(c.gstin)}</summary>
    <table><thead><tr><th>Item</th><th class="num">Billed qty</th><th class="num">Received</th><th class="num">Rate</th><th class="num">PO rate</th><th class="num">GST</th><th class="num">Amount</th></tr></thead>
      <tbody>${lines}</tbody></table>
    <pre class="doc">${esc(c.document_text)}</pre></details>
    ${exc}
    ${c.fraud_reported_by ? `<p class="stale-note">Reported as fraud by ${esc(c.fraud_reported_by)}. Its approval no longer counts as a past decision.</p>`
      : c.cleared ? `<details class="report"><summary class="muted">This turned out to be fraud?</summary><p class="muted small">Its approval is removed from memory. If it carries a known kind of warning sign, the agent will stop that trick at every vendor.</p><button id="btn-fraud">Report as fraud</button></details>` : ""}`;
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
    : e.known_fraud ? "Stopped · this trick has been used before"
    : d.recommended ? `Needs you · agent suggests ${d.recommended}`
    : d.flags.includes("STALE_PRECEDENTS") ? "Needs you · the old approvals no longer apply"
    : d.flags.includes("MEMORY_DOWN") ? "Needs you · memory is unavailable"
    : "Needs you · nothing like this in memory yet";
  const live = e.precedents.filter((p) => !p.stale);
  const stale = e.precedents.filter((p) => p.stale);
  const row = (p) => `
      <tr class="${p.stale ? "stale" : ""}" title="${esc(p.note)}">
        <td>${p.decided_on}</td><td>${esc(p.decided_by)}</td><td>${p.resolution}</td>
        <td class="num">${p.variance_pct.toFixed(2)}%</td>
        <td class="why">${p.stale ? "old contract" : `<span class="wbar" style="width:${Math.max(4, p.weight * 70)}px"></span> ${p.weight.toFixed(2)}`}</td>
      </tr>`;
  const table = (rows) => `<table class="prec"><thead><tr><th>Date</th><th>Decided by</th><th>Outcome</th><th class="num">Difference</th><th>How much it counts</th></tr></thead><tbody>${rows.map(row).join("")}</tbody></table>`;
  const rest = [...live.slice(3), ...stale];
  const prec = !e.precedents.length
    ? `<p class="muted small">No past decisions for this vendor and situation yet.</p>`
    : `${stale.length ? `<p class="stale-note"><b>${stale.length}</b> older decision${stale.length > 1 ? "s" : ""} ignored: made under a contract that no longer applies.</p>` : ""}
       ${live.length ? `<h3>Relied on ${live.length > 3 ? `the top 3 of ${live.length}` : live.length} past decision${live.length > 1 ? "s" : ""}</h3>${table(live.slice(0, 3))}` : ""}
       ${rest.length ? `<details><summary class="muted">Show all ${e.precedents.length}</summary>${table(rest)}</details>` : ""}`;
  const beliefs = e.beliefs.length ? `<details><summary class="muted">What Hindsight has consolidated about this vendor</summary>${e.beliefs.map((b) => `<div class="belief">${esc(b)}</div>`).join("")}</details>` : "";
  const form = `
    <div class="decide" data-type="${e.type}">
      <textarea rows="2" placeholder="Why? The reason is stored and guides the agent next time.">${esc(done ? e.note : "")}</textarea>
      <div class="btns">${["APPROVE", "HOLD", "DISPUTE", "BLOCK"].map((r) =>
        `<button data-res="${r}" class="${r === d.recommended && !done ? "sugg" : ""}">${r[0] + r.slice(1).toLowerCase()}</button>`).join("")}</div>
    </div>`;
  return `
    <div class="exc">
      <div class="exc-top"><span class="exc-type">${plain(e.type)}</span><span>${esc(e.summary)}</span>
        <span class="muted" style="margin-left:auto">${rs(e.amount_at_risk)} at risk</span></div>
      <div class="verdict ${verdictClass}"><b>${verdictText}</b>
        ${done && !byAgent ? "" : `<span class="conf-wrap" title="confidence">${pct(d.confidence)} <div class="conf"><div style="width:${pct(d.confidence)}"></div></div></span>`}</div>
      <div class="exc-body">
        <p class="lead-reason">${esc(d.reasons[d.reasons.length - 1] || "")}</p>
        <div class="flags">${d.flags.map((f) => `<span class="flag ${f}">${plain(f)}</span>`).join("")}
          ${d.reasons.length > 1 ? `<details class="all-reasons"><summary class="muted">all reasons</summary><ul class="reasons">${d.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></details>` : ""}</div>
        ${e.memory_error ? `<p class="flag">${esc(e.memory_error)}</p>` : ""}
        ${done && !byAgent ? `<p class="resolved-note">“${esc(e.note)}”<span>stored in memory</span></p>` : ""}
        ${prec}${beliefs}
        ${e.history.length > 1 ? `<details><summary class="muted">Decided ${e.history.length} times</summary><ul class="history">${e.history.map((h) =>
          `<li><b>${h.resolution[0] + h.resolution.slice(1).toLowerCase()}</b> by ${esc(h.by)}, ${new Date(h.at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}<br /><span class="muted">${esc(h.note)}</span></li>`).join("")}</ul></details>` : ""}
        ${done ? `<details><summary class="muted">Override this decision (replaces the memory)</summary>${form}</details>` : form}
      </div>
    </div>`;
}

function wireCase(c) {
  if ($("#btn-fraud")) $("#btn-fraud").onclick = async () => {
    busy(true);
    try {
      await api(`/api/cases/${encodeURIComponent(c.invoice_id)}/report-fraud`, {});
      await refresh();
      await openCase(c.invoice_id);
    } catch (err) { alert(err.message); } finally { busy(false); }
  };
  for (const a of document.querySelectorAll(".to-dossier")) a.onclick = (ev) => { ev.preventDefault(); openDossier(a.dataset.vendor); };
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
