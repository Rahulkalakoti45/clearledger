// The report on bills the company has already dealt with: what would the agent have done?

let pastFiles = null;  // sent again if the person wants to start with what was learned
let pastLessons = 0;

const DID = { APPROVE: "paid", HOLD: "held", DISPUTE: "disputed", BLOCK: "blocked" };
const WOULD = { APPROVE: "pay", HOLD: "hold", DISPUTE: "dispute", BLOCK: "block" };
const onDay = (iso) => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
const many = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function showPast(answer, files) {
  pastFiles = files;
  pastLessons = answer.report.lessons;
  $("#past-report").innerHTML = pastHtml(answer);
  $("#past-error").classList.add("hidden");
  $("#past").classList.remove("hidden");
  $("#past .modal-card").scrollTop = 0;
  $("#past-print").onclick = () => window.print();
  if ($("#past-start")) $("#past-start").onclick = startWithPast;
}

function pastHtml({ report: r, notes, example, can_start: canStart }) {
  const look = r.look.reduce((sum, group) => sum + group.amount, 0);
  const [first, second] = r.halves;
  return `<p class="eyebrow">${example ? "Example with made-up bills" : "Tested on your past bills"}</p>
    <h2 id="past-title">What the agent would have done</h2>
    <p>${many(r.bills, "bill")}, ${onDay(r.first_day)} to ${onDay(r.last_day)}. ${r.clean} had nothing wrong. The checks found <b>${many(r.problems, "problem")}</b>.</p>
    ${r.problems ? `<div class="end-stats past-stats">
      <div><b>${r.alone} of ${r.problems}</b><span>solved without asking</span></div>
      <div><b class="${r.alone_same === r.alone ? "good" : ""}">${r.alone ? `${r.alone_same} of ${r.alone}` : "–"}</b><span>of those, same answer as your team</span></div>
      <div><b class="${look ? "bad" : ""}">${rs(look)}</b><span>paid, but worth a look</span></div>
    </div>` : ""}
    ${r.few ? `<p class="stale-note">${r.problems ? `${many(r.problems, "problem")} is` : "No problems are"} too few to judge the agent. Add older bills for a fairer test.</p>` : ""}
    ${r.problems > 3 ? `<p>It started knowing nothing. In the first half it solved <b>${first.alone} of ${first.problems}</b> alone, in the second half <b>${second.alone} of ${second.problems}</b>. It asked a person ${many(r.asked, "time")}, and its suggestion matched your team ${r.asked_right} of those times.</p>` : ""}
    ${lookHtml(r.look)}
    ${differentHtml(r.different)}
    ${unseenHtml(r)}
    <h3>Time</h3>
    <p>About <b>${r.hours.before} hours</b> on these problems by hand, <b>${r.hours.after}</b> with the agent. This is an estimate: 12 minutes for a problem a person solves, half a minute to check one the agent solved.</p>
    ${notes.length || r.without_order ? `<h3>Good to know</h3><ul class="past-notes">${[
      ...(r.without_order ? [`${many(r.without_order, "bill")} without an order: the quantity was not checked, and the price only if there is a contract.`] : []),
      ...notes].map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
    <div class="end-btns no-print">
      ${example ? "" : canStart ? `<button class="primary" id="past-start">Start work with this experience</button>` : ""}
      <button id="past-print">Print or save as PDF</button></div>
    <p class="muted no-print">${example ? "Run ClearLedger on your own computer to test it on your own bills."
      : `The test ran on this computer and changed nothing. ${canStart ? `If you start work with it: ${esc(whereItGoes())}` : "To check new bills, add your order list too."}`}</p>`;
}

function lookHtml(groups) {
  if (!groups.length) return "";
  return `<h3>Paid, but worth a look</h3>
    <p>Here a check says too much was asked. There may be a good reason, so ask before you act.</p>
    ${groups.map((g) => `<details class="past-group"${g.count === 1 ? " open" : ""}><summary><b>${esc(g.vendor)}</b> ${esc(plain(g.type))}, ${many(g.count, "bill")}<span class="num">${rs(g.amount)}</span></summary>
      <ul>${g.bills.map((b) => `<li><b>${esc(b.number)}</b>, ${onDay(b.date)}: ${g.type === "DUPLICATE" ? "listed as paid twice. Was it paid twice, or typed twice?" : `${esc(b.summary)}.`}${b.reason ? ` <span class="muted">Your reason: ${esc(b.reason)}</span>` : ""}</li>`).join("")}</ul></details>`).join("")}`;
}

function differentHtml(rows) {
  if (!rows.length) return "";
  return `<h3>Where it would have answered differently</h3>
    <div class="scroll"><table><thead><tr><th>Bill</th><th>Problem</th><th>Your team</th><th>The agent would</th><th class="num">At stake</th></tr></thead><tbody>${rows.map((b) => `
      <tr><td><b>${esc(b.number)}</b><div class="muted">${esc(b.vendor)}</div></td><td>${esc(plain(b.type))}<div class="muted">${esc(b.why)}</div></td>
        <td>${DID[b.decision]}${b.reason ? `<div class="muted">${esc(b.reason)}</div>` : ""}</td><td>${WOULD[b.agent] || "ask"}</td><td class="num">${rs(b.amount)}</td></tr>`).join("")}</tbody></table></div>`;
}

function unseenHtml(r) {
  if (!r.unseen_count && !r.unclear) return "";
  return `<h3>What it could not see</h3>
    ${r.unseen_count ? `<p>Your team stopped ${many(r.unseen_count, "bill")} in which the checks found nothing. Things that are not on the bill, such as damaged goods, still need a person.</p>
      <ul class="past-notes">${r.unseen.map((b) => `<li><b>${esc(b.number)}</b>, ${onDay(b.date)}: ${DID[b.decision]}${b.reason ? `, “${esc(b.reason)}”` : ""}</li>`).join("")}</ul>` : ""}
    ${r.unclear ? `<p>${many(r.unclear, "bill")} had several problems and one decision, so it is not clear which problem was meant. Left out of the numbers above.</p>` : ""}`;
}

async function startWithPast() {
  if (!state.company && state.processed && !confirm("This clears the demo and what it has learned. Continue?")) return;
  const button = $("#past-start");
  button.disabled = true;
  // Hindsight takes in about 100 decisions a minute.
  const minutes = Math.ceil(pastLessons / 100);
  button.textContent = `Learning from ${many(pastLessons, "decision")}…${state.memory === "hindsight" ? ` about ${many(minutes, "minute")}` : ""}`;
  try {
    await api("/api/company", { files: pastFiles, keep: true });
    location.href = "/app?upload";
  } catch (err) {
    $("#past-error").textContent = err.message;
    $("#past-error").classList.remove("hidden");
    button.disabled = false;
    button.textContent = "Start work with this experience";
  }
}

async function openExampleReport() {
  const answer = await api("/api/company/example-report");
  closeCompany();
  showPast(answer, null);
}

const closePast = () => $("#past").classList.add("hidden");
document.querySelectorAll(".example-report").forEach((b) => (b.onclick = openExampleReport));
$("#past").onclick = (ev) => { if (ev.target.id === "past" || ev.target.classList.contains("modal-x")) closePast(); };
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closePast(); });
