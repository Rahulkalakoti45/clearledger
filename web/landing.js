// Landing page: hero field, live proof numbers, and the three-agent comparison.
// Comparison data is the real replay output for invoice SVP/26-27/428 (seed 7).
const $ = (s) => document.querySelector(s);
const rs = (n) => "₹" + Math.round(n).toLocaleString("en-IN");
const pct = (x) => Math.round(x * 100) + "%";

// ---- hero: a field of ledger rows; each dot is a decision flowing into memory --------
(function field() {
  const c = $("#ledger-field");
  const ctx = c.getContext("2d");
  let w, h, dots;
  const colors = ["45,212,191", "52,211,153", "167,243,208", "251,191,36"];
  function reset() {
    w = c.width = c.offsetWidth * devicePixelRatio;
    h = c.height = c.offsetHeight * devicePixelRatio;
    dots = Array.from({ length: 140 }, () => ({
      x: Math.random() * w, row: Math.floor(Math.random() * 28),
      v: (0.25 + Math.random() * 0.9) * devicePixelRatio,
      c: colors[Math.random() < 0.08 ? 3 : Math.floor(Math.random() * 3)],
      r: (0.8 + Math.random() * 1.8) * devicePixelRatio,
    }));
  }
  function frame() {
    ctx.clearRect(0, 0, w, h);
    const rowH = h / 28;
    ctx.strokeStyle = "rgba(255,255,255,0.025)";
    for (let i = 0; i < 28; i++) { ctx.beginPath(); ctx.moveTo(w * 0.35, i * rowH); ctx.lineTo(w, i * rowH); ctx.stroke(); }
    for (const d of dots) {
      d.x += d.v;
      if (d.x > w) { d.x = w * 0.3; d.row = Math.floor(Math.random() * 28); }
      const y = d.row * rowH + rowH / 2;
      const fade = Math.min(1, Math.max(0, (d.x - w * 0.32) / (w * 0.25)));
      ctx.fillStyle = `rgba(${d.c},${0.75 * fade})`;
      ctx.shadowColor = `rgba(${d.c},${fade})`;
      ctx.shadowBlur = 10 * devicePixelRatio;
      ctx.beginPath(); ctx.arc(d.x, y, d.r, 0, Math.PI * 2); ctx.fill();
      d.y = y; d.fade = fade;
    }
    ctx.shadowBlur = 0;
    for (let i = 0; i < dots.length; i++) for (let j = i + 1; j < dots.length; j++) {
      const a = dots[i], b = dots[j];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      if (dist < 70 * devicePixelRatio && a.fade > 0.5 && b.fade > 0.5) {
        ctx.strokeStyle = `rgba(45,212,191,${0.18 * (1 - dist / (70 * devicePixelRatio))})`;
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      }
    }
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) requestAnimationFrame(frame);
  }
  addEventListener("resize", reset);
  reset(); frame();
})();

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
  if (cl) {
    $('[data-stat="automation"]').textContent = pct(cl.automation_rate);
    $('[data-stat="wrong"]').textContent = rs(cl.wrong_approved_rupees);
    $('[data-stat="hours"]').textContent = cl.hours_saved.toFixed(0) + " h";
  }
  if (naive) $('[data-stat="naive"]').textContent = rs(naive.wrong_approved_rupees);

  const colors = { stateless: "#5b6b69", "naive-memory": "#fbbf24", clearledger: "#34d399" };
  const names = { stateless: "No memory", "naive-memory": "Naive memory", clearledger: "ClearLedger" };
  const W = 640, H = 300, n = Math.max(...reports.map((r) => r.weeks.length));
  const x = (i) => 44 + (W - 60) * (i / Math.max(n - 1, 1));
  const y = (v) => 16 + (H - 50) * (1 - v);
  const grid = [0, 0.25, 0.5, 0.75, 1].map((t) => `<line x1="44" x2="${W - 16}" y1="${y(t)}" y2="${y(t)}" stroke="#1c262d"/>
      <text x="36" y="${y(t) + 4}" text-anchor="end" font-size="11" fill="#8a9a98">${pct(t)}</text>`).join("");
  const lines = reports.map((r) => {
    const pts = r.weeks.map((wk, i) => `${x(i)},${y(wk.automation_rate)}`).join(" ");
    return `<polyline fill="none" stroke="${colors[r.mode]}" stroke-width="${r.mode === "clearledger" ? 3.2 : 2}" stroke-linejoin="round" points="${pts}"/>`;
  }).join("");
  const ticks = Array.from({ length: n }, (_, i) => `<text x="${x(i)}" y="${H - 12}" text-anchor="middle" font-size="11" fill="#8a9a98">W${i + 1}</text>`).join("");
  $("#chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" font-family="Inter, system-ui">${grid}${ticks}${lines}</svg>
    <p class="tiny" style="margin:8px 4px 0">Share of each week's exceptions resolved without a human</p>`;
  $("#proof-table").innerHTML = `<thead><tr><th>Agent</th><th class="n">Automated</th><th class="n">Accuracy alone</th><th class="n">Wrongly paid</th></tr></thead><tbody>
    ${reports.map((r) => `<tr class="${r.mode === "clearledger" ? "win" : ""}"><td><span class="dot" style="background:${colors[r.mode]}"></span>${names[r.mode]}</td>
      <td class="n">${pct(r.automation_rate)}</td><td class="n">${(r.auto_accuracy * 100).toFixed(1)}%</td><td class="n">${rs(r.wrong_approved_rupees)}</td></tr>`).join("")}</tbody>`;
}).catch(() => {});
