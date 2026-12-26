// The workbench state, the inbox and stepping through invoices.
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
  for (const id of ["#btn-next", "#btn-ff", "#btn-reset", "#btn-upload", "#btn-story", "#btn-company"]) $(id).disabled = on;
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
  document.body.classList.toggle("own-company", state.company);
  const mem = { hindsight: "Hindsight", local: "Offline memory", none: "No memory" }[state.memory] || state.memory;
  $("#chip-status").textContent = state.company ? `${mem} · your company` : state.today ? `${mem} · day ${dayNumber(state.today)}` : `${mem} · not started`;
  $("#chip-status").classList.toggle("on", state.memory === "hindsight");
  $("#chip-status").title = `Memory: ${state.memory} · reader: ${state.llm || "deterministic parser"}` + (state.today ? ` · ${state.today}` : "");
  renderBand(state.band);
  tween("#k-processed", state.company ? state.cases.length : state.processed, (v) => (state.company ? Math.round(v) : `${Math.round(v)} / ${state.total}`));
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
    $("#inbox").innerHTML = state.company ? `<li class="inbox-empty">No bills yet.<br />Press <b>Upload invoice</b> to add one.</li>`
      : `<li class="inbox-empty">182 invoices are waiting in the mailroom.<br />Press <b>Next invoice</b> to start.</li>`;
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

const label = (s) => ({ STRAIGHT_THROUGH: "fine", AUTO_RESOLVED: "agent", NEEDS_REVIEW: "your turn", RESOLVED: "done" }[s] || s);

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
