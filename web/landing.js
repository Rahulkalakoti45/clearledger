// Home page: the three-AI comparison and the measured results.
// The comparison shows the real replay output for invoice SVP/26-27/428 (seed 7).
const PAST = [["5 November", "2.25%"], ["2 November", "2.78%"], ["30 October", "1.92%"], ["24 October", "1.94%"]];
const MODES = {
  none: { stamp: ["Asks you", "wait"], title: "It has no idea who this is.",
    why: "The 15th delivery charge from this vendor looks like the first. A person works it out again, every time.", past: null },
  naive: { stamp: ["Paid", "bad"], title: "Approved 14 times, so approved again.",
    why: "It never checks that the contract changed. ₹4,085 is paid that nobody owes.", past: "" },
  clear: { stamp: ["Asks you", "good"], title: "Those 14 approvals no longer count.",
    why: "They were made under the old contract. The new one includes delivery, so it stops and asks. Your answer becomes what it remembers.", past: "stale" },
};

function show(mode) {
  const m = MODES[mode], stamp = $("#verdict");
  for (const b of document.querySelectorAll(".toggle button")) b.setAttribute("aria-pressed", b.dataset.mode === mode);
  stamp.textContent = m.stamp[0];
  stamp.className = `stamp ${m.stamp[1]}`;
  void stamp.offsetWidth;  // so that the stamp lands again
  stamp.classList.add("lands");
  $("#why-title").textContent = m.title;
  $("#why").textContent = m.why;
  $("#memlist").innerHTML = m.past === null ? "" : PAST.map(([day, share]) =>
    `<li class="${m.past}"><span>${day}, ${share}</span><span>approved</span></li>`).join("") + `<li class="${m.past}"><span>and 10 more</span><span>approved</span></li>`;
}
for (const b of document.querySelectorAll(".toggle button")) b.onclick = () => show(b.dataset.mode);
show("clear");

const AI = {
  stateless: ["No memory", "#8a9891"], "naive-memory": ["Copies the past", "#c22a22"], clearledger: ["ClearLedger", "#0f5f4a"],
};
api("/api/eval").then((reports) => {
  if (!reports.length) return;
  const W = 640, H = 330, weeks = Math.max(...reports.map((r) => r.weeks.length));
  const x = (i) => 46 + (W - 62) * (i / Math.max(weeks - 1, 1)), y = (v) => 14 + (H - 50) * (1 - v);
  const text = (tx, ty, s, anchor) => `<text x="${tx}" y="${ty}" text-anchor="${anchor}" font-size="13" fill="#55635d">${s}</text>`;
  const grid = [0, .5, 1].map((t) => `<line x1="46" x2="${W - 16}" y1="${y(t)}" y2="${y(t)}" stroke="#d6ddd8"/>${text(38, y(t) + 4, pct(t), "end")}`).join("");
  const lines = reports.map((r) => `<polyline fill="none" stroke="${AI[r.mode][1]}" stroke-width="${r.mode === "clearledger" ? 4 : 2.5}" stroke-linejoin="round" ${r.mode === "naive-memory" ? 'stroke-dasharray="8 5"' : ""} points="${r.weeks.map((w, i) => `${x(i)},${y(w.automation_rate)}`).join(" ")}"/>`).join("");
  $("#chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="ClearLedger and the AI that copies the past both rise from 0 to about 100 percent; without memory it stays near 0.">${grid}${lines}${text(x(0), H - 10, "Week 1", "start")}${text(x(weeks - 1), H - 10, `Week ${weeks}`, "end")}</svg>`;
  $("#proof-table").innerHTML = `<thead><tr><th>AI</th><th class="n">Solved alone</th><th class="n">Wrongly paid</th></tr></thead><tbody>${reports.map((r) =>
    `<tr class="${r.mode === "clearledger" ? "win" : ""}"><td><span class="key" style="background:${AI[r.mode][1]}"></span>${AI[r.mode][0]}</td><td class="n">${pct(r.automation_rate)}</td><td class="n">${rs(r.wrong_approved_rupees)}</td></tr>`).join("")}</tbody>`;
}).catch(() => { $("#proof").hidden = true; });
