// Buttons, the right panel and start-up. Loaded last.
async function renderEval() {
  const reports = await api("/api/eval");
  if (!reports.length) { $("#eval").innerHTML = `<p class="muted">Run <code>clearledger eval</code> to generate the replay results.</p>`; return; }
  const colors = { stateless: "#5b6b69", "naive-memory": "#fbbf24", clearledger: "#34d399" };
  const W = 300, H = 150, n = Math.max(...reports.map((r) => r.weeks.length));
  const x = (i) => 28 + (W - 36) * (i / Math.max(n - 1, 1));
  const y = (v) => 10 + (H - 30) * (1 - v);
  const lines = reports.map((r) => `<polyline fill="none" stroke="${colors[r.mode]}" stroke-width="2.4" points="${r.weeks.map((w, i) => `${x(i)},${y(w.automation_rate)}`).join(" ")}"/>`).join("");
  const grid = [0, 0.5, 1].map((t) => `<line x1="28" x2="${W - 8}" y1="${y(t)}" y2="${y(t)}" class="grid"/><text x="2" y="${y(t) + 4}" font-size="9" class="tick">${pct(t)}</text>`).join("");
  render($("#eval"), `
    <svg viewBox="0 0 ${W} ${H}">${grid}${lines}<text x="28" y="${H - 4}" font-size="9" class="tick">week 1</text><text x="${W - 40}" y="${H - 4}" font-size="9" class="tick">week ${n}</text></svg>
    <table><thead><tr><th>Agent</th><th class="num">Auto</th><th class="num">Accuracy</th><th class="num">Wrongly paid</th></tr></thead><tbody>
    ${reports.map((r) => `<tr><td><span class="wbar" data-css="width:10px;background:${colors[r.mode]}"></span> ${r.mode}</td><td class="num">${pct(r.automation_rate)}</td><td class="num">${(r.auto_accuracy * 100).toFixed(1)}%</td><td class="num">${rs(r.wrong_approved_rupees)}</td></tr>`).join("")}
    </tbody></table>
    <p class="muted">Same 90 days of invoices. Naive memory copies the majority and gets caught by a contract change and by price creep. ClearLedger notices both.</p>`);
}

/* ---------- right panel tabs ---------- */
for (const t of document.querySelectorAll(".tabs button")) {
  t.onclick = () => {
    document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("on", b === t));
    $("#tab-ask").classList.toggle("hidden", t.dataset.tab !== "ask");
    $("#tab-proof").classList.toggle("hidden", t.dataset.tab !== "proof");
  };
}

$("#btn-next").onclick = $("#empty-next").onclick = () => step(1, false);
$("#empty-upload").onclick = openUpload;
$("#btn-ff").onclick = () => step(28, true);
$("#btn-reset").onclick = async () => {
  if (!confirm(state.company ? "Go back to the demo? Your company's data, its bills and everything the agent learned are deleted."
    : `Start over with "${$("#sel-memory").value}" memory? This wipes the memory bank.`)) return;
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

// The menu closes like any other: click elsewhere, press Escape, or choose something.
const menu = $("#menu");
document.addEventListener("click", (ev) => { if (!menu.contains(ev.target) || ev.target.closest("#menu button")) menu.open = false; });
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") menu.open = false; });

ensureSignedIn()
  .then(refresh)
  .then(() => {
    // "Memory is empty" is only true on day 1. After a reload, go back to work in progress.
    const query = new URLSearchParams(location.search);
    const wantsStory = query.has("story") && !me && !state.company;
    if (query.has("upload")) { history.replaceState(null, "", "/app"); openUpload(); }
    const open = state.cases.find((c) => c.status === "NEEDS_REVIEW") || state.cases[0];
    if (open && !wantsStory) return openCase(open.invoice_id);
    $("#case .empty").classList.remove("unknown");
    if (wantsStory) startStory();
  })
  .catch((err) => alert("Could not reach the API: " + err.message));
renderEval();

// With Band on, a clerk can decide a case from the Band room: pick that up here.
setInterval(async () => {
  if (!state?.band || story || document.hidden || $("#btn-next").disabled) return;
  const before = state.band.learned;
  await refresh().catch(() => {});
  if (state.band && state.band.learned !== before) {
    if (selected) openCase(selected).catch(() => { selected = null; renderInbox(); });
  }
}, 5000);
