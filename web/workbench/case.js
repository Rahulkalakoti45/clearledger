// One case: the bill on the desk, one question beside it, and the evidence folded away.

// What is odd about the bill, asked the way a colleague would.
const QUESTIONS = {
  PRICE_VARIANCE: "The price is higher than agreed. Pay it anyway?",
  QTY_MISMATCH: "They billed more than arrived. Pay it anyway?",
  FREIGHT_CHARGE: "They added a delivery charge. Pay it?",
  TAX_RATE_MISMATCH: "The GST looks wrong. Accept it?",
  GSTIN_MISMATCH: "The tax number isn't the usual one. Accept it?",
  DUPLICATE: "This bill has come before.",
};
const DONE = { APPROVE: "approved it", HOLD: "put it on hold", DISPUTE: "disputed it", BLOCK: "blocked it" };
const CHOICES = [["APPROVE", "Yes, approve"], ["DISPUTE", "No, dispute it"], ["HOLD", "Not yet, hold"], ["BLOCK", "Never pay, block"]];
const AGENT = "ClearLedger agent";

async function openCase(id) {
  selected = id;
  renderInbox();
  showCase(await api(`/api/cases/${encodeURIComponent(id)}`));
}

function showCase(c, banner = "") {
  const settled = c.exception_cases.every((e) => e.final !== null);
  const parts = c.exception_cases.map(questionHtml);
  render($("#case"), `<div class="case-view">
    <div class="case-desk">${billHtml(c)}</div>
    <div class="case-ask">${banner ? `<p class="uploaded-banner">${banner}</p>` : ""}
      ${parts.join("") || `<section class="ask"><h2>Nothing to decide.</h2><p class="lead">It matches the order, the goods received and the contract, so it goes on to payment release.</p></section>`}
      ${c.fraud_reported_by ? `<p class="stale-note">Reported as fraud by ${esc(c.fraud_reported_by)}. Its approval no longer counts as a past decision.</p>` : ""}
      <div class="more">
        <a href="#" class="to-dossier" data-vendor="${esc(c.vendor_id)}">What it knows about ${esc(c.vendor)}</a>
        <details><summary>Compare the bill with the order</summary>${linesHtml(c)}</details>
        ${settled && c.cleared && !c.fraud_reported_by ? `<details><summary>This turned out to be fraud</summary><p>Its approval is removed from memory. If it carries a known kind of warning sign, the agent will stop that trick at every vendor.</p><button id="btn-fraud">Report as fraud</button></details>` : ""}
      </div>
    </div></div>`);
  wireCase(c);
}

// The bill as paper, with whatever is odd underlined in red and the outcome stamped on it.
function billHtml(c) {
  const odd = new Set(c.exception_cases.map((e) => e.type));
  const row = (name, value, crooked) => crooked
    ? `<dt class="crooked"><mark>${name}</mark></dt><dd class="crooked"><mark>${value}</mark></dd>` : `<dt>${name}</dt><dd>${value}</dd>`;
  const lines = c.lines.map((l) => row(`${l.qty.toLocaleString("en-IN")} × ${esc(l.description)}`, rs(l.amount),
    (odd.has("PRICE_VARIANCE") && l.po_price && l.unit_price > l.po_price + 0.005) || (odd.has("QTY_MISMATCH") && l.qty > l.received))).join("");
  const number = odd.has("DUPLICATE") ? `<mark class="twice">${esc(c.invoice_number)}</mark>` : esc(c.invoice_number);
  return `<div class="bill"><header><b>${esc(c.vendor)}</b><span>${number}<br />${c.date}</span></header>
    <dl>${lines}${c.freight ? row("Delivery charge", rs(c.freight), odd.has("FREIGHT_CHARGE")) : ""}
      ${row("GST", rs(c.tax), odd.has("TAX_RATE_MISMATCH"))}
      <dt class="sum">Total</dt><dd class="sum">${rs(c.total)}</dd></dl>
    <p class="gstin">GSTIN ${odd.has("GSTIN_MISMATCH") ? `<mark class="twice">${esc(c.gstin)}</mark>` : esc(c.gstin)}</p>${stampOf(c)}</div>`;
}

// The outcome of the whole bill: its most serious decision. Nothing until all are made.
function stampOf(c) {
  const finals = c.exception_cases.map((e) => e.final);
  if (finals.includes(null)) return "";
  const [word, look] = finals.includes("BLOCK") ? ["Blocked", "bad"] : finals.includes("DISPUTE") ? ["Disputed", "bad"]
    : finals.includes("HOLD") ? ["On hold", "wait"] : ["Approved", "good"];
  return `<span class="stamp ${look} lands">${word}</span>`;
}

function questionHtml(e) {
  const d = e.decision, done = e.final !== null, byAgent = e.resolved_by === AGENT;
  const reason = d.reasons[d.reasons.length - 1] || "";
  const stale = e.precedents.filter((p) => p.stale).length;
  const title = byAgent ? `The agent ${DONE[e.final]}.` : done ? `${esc(e.resolved_by)} ${DONE[e.final]}.`
    : e.known_fraud ? "Stopped. This trick has been used before." : QUESTIONS[e.type] || plain(e.type);
  const advice = done && !byAgent ? "" : `<p class="lead"><b>${byAgent ? "Why:" : d.recommended ? `The agent suggests: ${d.recommended.toLowerCase()}.` : "Why it asks you:"}</b> ${esc(reason)}</p>`;
  const flags = d.flags.filter((f) => f !== "NOVEL").map((f) => `<span class="flag ${f}">${plain(f)}</span>`).join("");
  return `<section class="ask ${done ? "done" : "open"}"><h2>${title}</h2>
    <p class="fact">${esc(e.summary)}. ${rs(e.amount_at_risk)} at stake.</p>
    ${advice}
    ${flags ? `<p class="flags">${flags}</p>` : ""}
    ${stale ? `<p class="stale-note"><b>${stale}</b> older decision${stale > 1 ? "s" : ""} ignored: made under a contract that no longer applies.</p>` : ""}
    ${e.memory_error ? `<p class="flag">${esc(e.memory_error)}</p>` : ""}
    ${compareHtml(e)}
    ${done && !byAgent ? `<p class="resolved-note">“${esc(e.note)}”<span>Remembered for next time</span></p>` : ""}
    ${done ? "" : formHtml(e)}
    ${evidenceHtml(e)}
    ${done && e.type !== "DUPLICATE" ? `<details><summary>Change this decision</summary>${formHtml(e)}</details>` : ""}</section>`;
}

// The same bill with memory off and on, and what an AI that only copies the past would do.
const ALONE = { APPROVE: "Approves it", HOLD: "Puts it on hold", DISPUTE: "Disputes it", BLOCK: "Blocks it" };
function compareHtml(e) {
  if (!e.compare || state.memory === "none") return "";
  const { off, copy } = e.compare, on = e.decision;
  const alone = (d) => d.outcome === "AUTO_RESOLVED";
  const live = e.precedents.filter((p) => !p.stale).length, stale = e.precedents.length - live;
  const decisions = (n) => `${n} past decision${n > 1 ? "s" : ""}`;
  const withMemory = e.known_fraud ? "Stops it. This trick was reported before."
    : alone(on) ? `${ALONE[on.recommended]} alone, from ${decisions(live)}.`
    : on.flags.includes("BACKDATED") ? "Asks a person. It is dated before the new contract, but came after it."
    : on.flags.includes("DRIFT") ? "Asks a person. This price keeps rising, bill after bill."
    : on.flags.includes("OUTSIDE_LEARNED_RANGE") ? "Asks a person. This is more than a person ever approved."
    : on.flags.includes("ABOVE_PRICE_LIMIT") ? "Asks a person. The price is too far above what was agreed."
    : on.recommended ? `Asks a person, and suggests: ${on.recommended.toLowerCase()}.`
    : stale ? `Asks a person. It knows ${decisions(stale)} no longer count${stale > 1 ? "" : "s"}.`
    : "Asks a person too. Nothing like this is in memory yet, so the answer teaches it.";
  const differs = alone(copy) && !(alone(on) && on.recommended === copy.recommended);
  const pays = copy.recommended === "APPROVE";
  return `<dl class="compare" aria-label="The same bill with memory off and on">
    <dt>Memory off</dt><dd>${alone(off) ? `${ALONE[off.recommended]} alone.` : "Asks a person, every time."}</dd>
    <dt class="on">Memory on</dt><dd class="on">${withMemory}</dd>
    ${differs ? `<dt class="${pays ? "bad" : ""}">Copies the past</dt><dd class="${pays ? "bad" : ""}">${pays ? `Pays the ${rs(e.amount_at_risk)} without asking.` : `${ALONE[copy.recommended]} without asking.`}</dd>` : ""}
  </dl>`;
}

function formHtml(e) {
  const done = e.final !== null, id = `why-${e.type}`;
  return `<div class="decide" data-type="${e.type}">
    <label for="${id}">Your reason. The agent learns from it.</label>
    <textarea id="${id}" rows="2" placeholder="For example: agreed with their sales team in June">${esc(done ? e.note : "")}</textarea>
    <div class="btns">${CHOICES.map(([r, words]) => `<button data-res="${r}" class="${r === e.decision.recommended && !done ? "sugg" : ""}">${words}</button>`).join("")}</div>
  </div>`;
}

// Everything behind the answer, for those who want to check it.
function evidenceHtml(e) {
  const live = e.precedents.filter((p) => !p.stale), stale = e.precedents.filter((p) => p.stale);
  const count = live.length ? `See the ${live.length} past decision${live.length > 1 ? "s" : ""} behind this` : "See how it decided";
  const reasons = e.decision.reasons.length > 1 ? `<ul class="reasons">${e.decision.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : "";
  const rest = [...live.slice(3), ...stale];
  const tables = `${live.length ? precedentTable(live.slice(0, 3)) : ""}${rest.length ? `<details><summary>${live.length ? `Show all ${e.precedents.length}` : `Show the ${rest.length} ignored`}</summary>${precedentTable(rest)}</details>` : ""}`;
  const beliefs = e.beliefs.length ? `<h3>What Hindsight has noticed about this vendor</h3>${e.beliefs.map((b) => `<div class="belief">${esc(b)}</div>`).join("")}` : "";
  const history = e.history.length > 1 ? `<h3>Decided ${e.history.length} times</h3><ul class="history">${e.history.map((h) =>
    `<li><b>${h.resolution[0] + h.resolution.slice(1).toLowerCase()}</b> by ${esc(h.by)}, ${new Date(h.at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}<br /><span class="muted">${esc(h.note)}</span></li>`).join("")}</ul>` : "";
  const all = reasons + tables + beliefs + history;
  return all ? `<details class="evidence"><summary>${count}</summary>${all}</details>` : "";
}

function precedentTable(precedents) {
  return `<div class="scroll"><table class="prec"><thead><tr><th>Date</th><th>Decided by</th><th>Outcome</th><th class="num">Difference</th><th>How much it counts</th></tr></thead><tbody>${precedents.map((p) => `
    <tr class="${p.stale ? "stale" : ""}" title="${esc(p.note)}"><td>${p.decided_on}</td><td>${esc(p.decided_by)}${p.by_agent ? `<div class="muted">counts half</div>` : ""}</td><td>${p.resolution.toLowerCase()}</td>
      <td class="num">${p.variance_pct.toFixed(2)}%</td>
      <td class="why">${p.stale ? "old contract" : `<span class="wbar" data-css="width:${Math.max(4, p.weight * 70)}px"></span> ${p.weight.toFixed(2)}`}</td></tr>`).join("")}</tbody></table></div>`;
}

function linesHtml(c) {
  const lines = c.lines.map((l) => `
    <tr><td>${esc(l.description)}<div class="muted">HSN ${esc(l.hsn)}, GST ${l.gst_rate}%</div></td>
      <td class="num ${l.qty > l.received ? "bad" : ""}">${l.qty}</td><td class="num">${l.received}</td>
      <td class="num ${l.po_price && l.unit_price > l.po_price + 0.005 ? "bad" : ""}">${l.unit_price.toFixed(2)}</td><td class="num">${l.po_price?.toFixed(2) ?? "–"}</td></tr>`).join("");
  return `<p>Order ${esc(c.po_number)}, contract version ${c.contract_version}.</p>
    <div class="scroll"><table><thead><tr><th>Item</th><th class="num">Billed</th><th class="num">Received</th><th class="num">Rate</th><th class="num">Agreed rate</th></tr></thead><tbody>${lines}</tbody></table></div>
    <pre class="doc">${esc(c.document_text)}</pre>`;
}

function wireCase(c) {
  const save = async (path, body) => {
    busy(true);
    try {
      await api(`/api/cases/${encodeURIComponent(c.invoice_id)}/${path}`, body);
      await refresh();
      await openCase(c.invoice_id);
    } catch (err) { alert(err.message); } finally { busy(false); }
  };
  if ($("#btn-fraud")) $("#btn-fraud").onclick = () => save("report-fraud", {});
  for (const a of document.querySelectorAll(".to-dossier")) a.onclick = (ev) => { ev.preventDefault(); openDossier(a.dataset.vendor); };
  for (const box of document.querySelectorAll(".decide")) {
    for (const button of box.querySelectorAll("button")) {
      button.onclick = () => save("resolve", {
        exception_type: box.dataset.type, resolution: button.dataset.res,
        note: box.querySelector("textarea").value.trim() || `${button.dataset.res} per AP review`,
      });
    }
  }
}
