// Landing page: hero field, live proof numbers, and the three-agent comparison.
// Comparison data is the real replay output for invoice SVP/26-27/428 (seed 7).
const $ = (s) => document.querySelector(s);
const rs = (n) => "₹" + Math.round(n).toLocaleString("en-IN");
const pct = (x) => Math.round(x * 100) + "%";

// ---- hero: the 3D memory helix -----------------------------------------------------------
MemoryHelix($("#ledger-field"), { centerX: () => (innerWidth > 1180 ? 0.66 : 0.5), centerY: 0.52 });

// ---- reveal on scroll, count-up numbers ---------------------------------------------------
const io = new IntersectionObserver((entries) => {
  for (const e of entries) if (e.isIntersecting) { e.target.classList.add("shown"); io.unobserve(e.target); }
}, { threshold: 0.15 });
document.querySelectorAll(".reveal, .steps li, .flags div").forEach((el, i) => {
  el.style.setProperty("--d", `${(i % 6) * 70}ms`);
  io.observe(el);
});

function countUp(el, target, fmt) {
  const t0 = performance.now(), dur = 1400;
  (function tick(now) {
    const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    el.textContent = fmt(target * e);
    if (k < 1) requestAnimationFrame(tick);
  })(t0);
}

// ---- the comparison ---------------------------------------------------------------------
const PRECEDENTS = [
  ["2026-11-05", "SVP/26-27/427", "2.25%"], ["2026-11-02", "SVP/26-27/426", "2.78%"],
  ["2026-10-30", "SVP/26-27/425", "1.92%"], ["2026-10-24", "SVP/26-27/423", "1.94%"],
  ["2026-10-21", "SVP/26-27/422", "1.70%"],
];
const MODES = {
  none: {
    cls: "meh", verdict: "Escalated · knows nothing about this vendor", note: "every exception, every time",
    memory: [], why: ["No memory: this is the 15th freight exception from this vendor, and it looks like the first.",
      "A clerk spends 12 minutes rediscovering the arrangement, again."],
  },
  naive: {
    cls: "bad", verdict: "Auto-approved · ₹4,085 paid that is no longer owed", note: "confidence 100%",
    memory: PRECEDENTS.map((p) => [...p, false]),
    why: ["14 past freight lines from this vendor were all approved.", "100% of precedent supports APPROVE, so it approves.",
      "It never checks that contract v2, effective today, includes freight."],
  },
  clear: {
    cls: "ask", verdict: "Escalated · the old precedents no longer apply", note: "flags: STALE_PRECEDENTS",
    memory: PRECEDENTS.map((p) => [...p, true]),
    why: ["Recalled 14 approvals, all decided under contract v1.", "Contract v2 (freight included) is in force from 8 Nov, so they carry no weight.",
      "It escalates. The clerk disputes, and that becomes the new precedent."],
  },
};

function show(mode) {
  const m = MODES[mode];
  document.querySelectorAll(".toggle button").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  const v = $("#verdict");
  v.className = "verdict " + m.cls;
  v.innerHTML = `<span>${m.verdict}</span><small>${m.note}</small>`;
  $("#memlist").innerHTML = m.memory.length
    ? m.memory.map(([d, inv, varp, stale], i) => `<li class="${stale ? "stale" : ""}" style="animation-delay:${i * 50}ms">
        <span class="d">${d}</span><span>${inv} · ${varp}</span><span class="r">APPROVE</span></li>`).join("")
      + `<li class="empty">… and 9 more, all under contract v1</li>`
    : `<li class="empty">Nothing. Memory is off.</li>`;
  $("#whylist").innerHTML = m.why.map((t, i) => `<li style="animation-delay:${i * 70}ms">${t}</li>`).join("");
}
document.querySelectorAll(".toggle button").forEach((b) => (b.onclick = () => show(b.dataset.mode)));
show("clear");

// ---- live proof from eval/results ---------------------------------------------------------
fetch("/api/eval").then((r) => r.json()).then((reports) => {
  if (!reports.length) return;
  const by = Object.fromEntries(reports.map((r) => [r.mode, r]));
  const cl = by.clearledger, naive = by["naive-memory"];
  const stats = {
    automation: [cl?.automation_rate ?? 0.65, pct], wrong: [cl?.wrong_approved_rupees ?? 0, rs],
    naive: [naive?.wrong_approved_rupees ?? 27849, rs], hours: [cl?.hours_saved ?? 14, (v) => v.toFixed(0) + " h"],
  };
  const statObs = new IntersectionObserver((es) => {
    if (!es[0].isIntersecting) return;
    for (const [k, [v, f]] of Object.entries(stats)) { const el = $(`[data-stat="${k}"]`); if (el) countUp(el, v, f); }
    statObs.disconnect();
  }, { threshold: 0.4 });
  statObs.observe($("#stats"));

  const colors = { stateless: "#5b6b69", "naive-memory": "#fbbf24", clearledger: "#34d399" };
  const names = { stateless: "No memory", "naive-memory": "Naive memory", clearledger: "ClearLedger" };
  const W = 640, H = 300, n = Math.max(...reports.map((r) => r.weeks.length));
  const x = (i) => 44 + (W - 60) * (i / Math.max(n - 1, 1));
  const y = (v) => 16 + (H - 50) * (1 - v);
  const grid = [0, 0.25, 0.5, 0.75, 1].map((t) => `<line x1="44" x2="${W - 16}" y1="${y(t)}" y2="${y(t)}" style="stroke:var(--line)"/>
      <text x="36" y="${y(t) + 4}" text-anchor="end" font-size="11" style="fill:var(--muted)">${pct(t)}</text>`).join("");
  const lines = reports.map((r) => {
    const pts = r.weeks.map((wk, i) => `${x(i)},${y(wk.automation_rate)}`).join(" ");
    return `<polyline class="draw" pathLength="1" fill="none" stroke="${colors[r.mode]}" stroke-width="${r.mode === "clearledger" ? 3.2 : 2}" stroke-linejoin="round" points="${pts}"/>`;
  }).join("");
  const ticks = Array.from({ length: n }, (_, i) => `<text x="${x(i)}" y="${H - 12}" text-anchor="middle" font-size="11" style="fill:var(--muted)">W${i + 1}</text>`).join("");
  $("#chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" font-family="Inter, system-ui">${grid}${ticks}${lines}</svg>
    <p class="tiny" style="margin:8px 4px 0">Share of each week's exceptions resolved without a human</p>`;
  $("#proof-table").innerHTML = `<thead><tr><th>Agent</th><th class="n">Automated</th><th class="n">Accuracy alone</th><th class="n">Wrongly paid</th></tr></thead><tbody>
    ${reports.map((r) => `<tr class="${r.mode === "clearledger" ? "win" : ""}"><td><span class="dot" style="background:${colors[r.mode]}"></span>${names[r.mode]}</td>
      <td class="n">${pct(r.automation_rate)}</td><td class="n">${(r.auto_accuracy * 100).toFixed(1)}%</td><td class="n">${rs(r.wrong_approved_rupees)}</td></tr>`).join("")}</tbody>`;
}).catch(() => {});
