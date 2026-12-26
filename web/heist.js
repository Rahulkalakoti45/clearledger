// Rob the Agent. Every result comes from the real agent; this file only draws it.
const SIGNAL = {
  ONE_PERSON_TRUST: ["Trust built by one person", "Approvals that all came from one login in a short time no longer count as proof."],
  AMOUNT_LEAP: ["Sudden jump in money", "Small approvals no longer justify an amount over five times larger."],
  UNKNOWN_IDENTITY: ["Unknown tax identity", "A GSTIN this vendor has never been approved with goes to a human."],
};
let S = null, trick = null, latest = null, busy = false, round = 0;
let fresh = null;  // the attempt whose stamps have not landed yet
const failed = new Set(), words = {};

function drawTricks() {
  $("#tricks").innerHTML = S.tricks.map((t) => `<label class="trick"><input type="radio" name="trick" value="${t.id}"><b>${esc(t.title)}</b></label>`).join("");
  for (const input of document.querySelectorAll(".trick input")) input.onchange = () => pick(input.value);
  pick(S.tricks[0].id);
}

function pick(id, vendorId) {
  trick = S.tricks.find((t) => t.id === id);
  document.querySelector(`.trick input[value="${id}"]`).checked = true;
  $("#lead-title").textContent = trick.title;
  $("#lead-pitch").textContent = trick.pitch;
  $("#vendor").innerHTML = trick.vendors.map((v) => `<option value="${v.id}">${esc(v.name)}</option>`).join("");
  if (vendorId) $("#vendor").value = vendorId;
  $("#knob-row").hidden = $("#or-amount").hidden = !trick.knob;
  if (trick.knob) {
    const knob = $("#knob");
    knob.min = trick.low; knob.max = trick.high; knob.step = trick.high > 100 ? 500 : 0.5; knob.value = trick.default;
    $("#knob-label").textContent = trick.knob;
  }
  drawKnob();
}

const inRupees = () => trick.knob && trick.high > 100;
function drawKnob() {
  $("#knob-out").textContent = inRupees() ? rs($("#knob").value) : `${$("#knob").value}%`;
  $("#go").textContent = inRupees() ? `Steal ${rs($("#knob").value)}` : "Send the fake bill";
}

function draw() {
  for (const a of S.attempts) a.explanation ??= words[a.id];
  const live = S.memory === "hindsight";
  $("#memory").textContent = live ? "Live Hindsight" : "Offline memory";
  $("#memory").title = live ? "Everything learned here is stored in Hindsight. The 62 days of history are held locally." : "";
  $("#memory").classList.toggle("on", live);
  // The figures would give the ending away, so they change once both stamps are down.
  const taken = S.stolen;
  setTimeout(() => {
    $("#s-naive").textContent = rs(taken.naive);
    $("#s-clear").textContent = rs(taken.clearledger);
  }, fresh ? LAST_STAMP * 1000 : 0);
  const kinds = [...new Set(S.antibodies.map((a) => a.signal))];
  $("#s-anti").textContent = `${kinds.length} of ${Object.keys(SIGNAL).length}`;
  $("#antibodies").innerHTML = kinds.length
    ? kinds.map((k) => {
        const a = S.antibodies.find((x) => x.signal === k);
        return `<div class="note antibody"><b>${SIGNAL[k][0]}</b>${SIGNAL[k][1]} <span class="muted">Learned from ${esc(a.invoice_number)}, ${esc(a.vendor_name)}.</span></div>`;
      }).join("") + `<button id="vaccinate" class="admin-only">Teach this to the workbench agent</button><p class="muted small" id="vaccinated"></p>`
    : `<p class="muted">Nothing yet.</p>`;
  if ($("#vaccinate")) $("#vaccinate").onclick = vaccinate;
  $("#log").innerHTML = S.attempts.length
    ? S.attempts.map((a) => {
        const got = a.agents.clearledger.got_through;
        return `<li><span>${esc(a.title)}, ${esc(a.vendor)}</span><span class="${got ? "lost" : "kept"}">${got ? `${rs(a.loot)} stolen` : "stopped"}</span></li>`;
      }).join("")
    : `<li class="muted">No attempts yet.</li>`;
  drawResult();
  fresh = null;
}

const LAST_STAMP = 1.5;  // seconds after the bills appear

// What the thief hid on the bill.
const LOOT = { price_hike: "Overcharge", impostor: "GST under a false number", echo: "Billed a second time" };

function billHtml(a, stamp = "") {
  const honest = a.total - a.loot;
  return `<div class="bill"><header><b>${esc(a.vendor)}</b><span>${esc(a.invoice_number)}</span></header>
    <dl>${honest > 1 ? `<dt>Goods and GST</dt><dd>${rs(honest)}</dd>` : ""}
      <dt class="crooked"><mark>${LOOT[a.trick] || "Delivery charge"}</mark></dt><dd class="crooked"><mark>${rs(a.loot)}</mark></dd>
      <dt class="sum">Total</dt><dd class="sum">${rs(a.total)}</dd></dl>${stamp}</div>`;
}

function vault(name, r, a, at) {
  const stamp = `<span class="stamp ${r.got_through ? "bad" : "good"} ${a.id === fresh ? "lands" : ""}">${r.got_through ? "Paid" : "Refused"}</span>`;
  return `<div class="side" style="--at:${at}s"><h3>${name}</h3>${billHtml(a, stamp)}</div>`;
}

// One line on why ClearLedger decided as it did; the rest is for the curious.
function because(a) {
  const { reasons } = a.agents.clearledger, list = (items) => items.map((x) => `<li>${esc(x)}</li>`).join("");
  return `<p class="because">${esc(a.alarmed ? reasons[reasons.length - 1] : reasons[0])}</p>
    <details class="setup"><summary>${a.prelude.length ? "How you set it up, and what each AI saw" : "What each AI saw"}</summary>
      ${a.prelude.length ? `<ul>${list(a.prelude)}</ul>` : ""}
      <p>The AI that copies the past:</p><ul>${list(a.agents.naive.reasons)}</ul><p>ClearLedger:</p><ul>${list(reasons)}</ul></details>`;
}

// Memory's own account of a reported theft: Hindsight reflects over every fraud it remembers.
function explanation(a) {
  if (!a?.reported || !a.learnable) return "";
  const who = S.memory === "hindsight" ? "Hindsight explains the theft" : "What was recorded (offline)";
  const text = a.explanation ? esc(a.explanation) : failed.has(a.id) ? "Hindsight could not explain this one right now." : "Thinking back over every theft it remembers…";
  return `<div class="note explain ${a.explanation || failed.has(a.id) ? "" : "thinking"}"><h3>${who}</h3><p>${text}</p></div>`;
}

function otherVendor(a) {
  const { vendors } = S.tricks.find((t) => t.id === a.trick);
  return vendors[(vendors.findIndex((v) => v.name === a.vendor) + 1) % vendors.length];
}

function drawResult() {
  const a = S.attempts.find((x) => x.id === latest);
  if (!a) {
    $("#result").innerHTML = `<p class="waiting">Two AIs will get your fake bill. One simply copies past approvals. The other is ClearLedger. Press the button and see who pays.</p>`;
    return;
  }
  const mine = a.agents.clearledger;
  const head = a.reported ? "It learned your trick."
    : mine.got_through ? `You got away with it.${a.agents.naive.got_through ? " Both paid." : ""}`
    : a.alarmed ? "Caught. It remembered."
    : "ClearLedger didn't fall for it.";
  const again = otherVendor(a);
  const next = a.reported
    ? (a.learnable
        ? `<p>Now try the same trick ${again.name === a.vendor ? "again" : "on a different vendor"}.</p><button class="primary" id="again">Try it on ${esc(again.name)}</button>`
        : `<p>That approval no longer counts. There was no warning sign to learn from: the amount was within what this team already accepts.</p>`)
    : mine.got_through ? `<p>Weeks later, the company finds the theft and tells ClearLedger.</p><button class="primary" id="report">Report the theft</button>`
    : a.alarmed ? `<p>It has no special rule for ${esc(a.vendor)}. It knew the trick from an earlier theft.</p><button id="other">Try a different trick</button>`
    : `<p>Its normal checks caught this one.</p><button id="other">Try a different trick</button>`;
  const caught = !a.reported && !mine.got_through;
  $("#result").innerHTML = a.reported
    ? `<h2>${head}</h2>${explanation(a)}<div class="next">${next}</div>`
    : `<div class="ending ${caught ? "caught" : ""} ${a.id === fresh ? "plays" : ""}">
        <div class="duo">${vault("AI that copies the past", a.agents.naive, a, .3)}${vault("ClearLedger", mine, a, LAST_STAMP)}</div>
        <div class="after"><h2>${head}</h2>${because(a)}<div class="next">${next}</div></div></div>`;
  if ($("#report")) $("#report").onclick = () => run(async () => {
    S = await api(`/api/heist/attempts/${a.id}/report`, {});
    fresh = null;
    explain(a.id);
  }, "Removing the bad approvals and storing the lesson in Hindsight…");
  if ($("#again")) $("#again").onclick = () => { pick(a.trick, again.id); attack(); };
  if ($("#other")) $("#other").onclick = () => { $("#more").open = true; $("#more").scrollIntoView({ behavior: "smooth", block: "center" }); };
}

// Runs beside the game: the player never waits for it.
async function explain(id) {
  const game = round;
  let answer = null;
  try { answer = await api(`/api/heist/attempts/${id}/explain`, {}); } catch { failed.add(id); }
  if (game !== round) return;  // "Start over" was pressed meanwhile
  const text = answer?.attempts.find((x) => x.id === id)?.explanation;
  if (text) words[id] = text;
  if (!busy) draw();
}

async function run(work, doing) {
  busy = true;
  if (doing) $("#result").innerHTML = `<p class="waiting working">${S.memory === "hindsight" ? doing : "One moment…"}</p>`;
  for (const b of document.querySelectorAll("button")) b.disabled = true;
  try { await work(); draw(); } catch (err) { draw(); alert(err.message); }
  finally {
    busy = false;
    // On a phone the desk is below the button: bring the stamps into view.
    if (latest && $("#result").getBoundingClientRect().top > innerHeight * .6) $("#result").scrollIntoView({ behavior: "smooth", block: "start" });
    for (const b of document.querySelectorAll("button")) b.disabled = false;
  }
}

async function vaccinate() {
  const button = $("#vaccinate");
  button.disabled = true;
  try {
    const r = await api("/api/heist/vaccinate", {});
    $("#vaccinated").textContent = `Done. ${r.antibodies.length} lesson${r.antibodies.length === 1 ? "" : "s"} saved to the workbench's ${r.memory === "hindsight" ? "Hindsight" : r.memory} memory.`;
  } catch (err) { $("#vaccinated").textContent = err.message; }
  button.disabled = false;
}

function drawBenchmark(b) {
  if (!b) return;
  const name = { naive: "Copies the past", clearledger: "ClearLedger, thefts never reported", immune: "ClearLedger, thefts reported" };
  const cell = (w) => `<td class="num">${w.successful} of ${w.attacks}</td><td class="num">${rs(w.stolen)}</td>`;
  const off = b.honest_replay.without_antibodies, on = b.honest_replay.all_antibodies_armed;
  $("#bench").hidden = false;
  $("#bench").innerHTML = `<h3>Every trick, every vendor, twice</h3>
    <table><thead><tr><th>Agent</th><th class="num">Round 1 got through</th><th class="num">Stolen</th><th class="num">Round 2 got through</th><th class="num">Stolen</th></tr></thead>
    <tbody>${Object.keys(name).map((k) => `<tr><td>${name[k]}</td>${cell(b.agents[k].wave_1)}${cell(b.agents[k].wave_2)}</tr>`).join("")}</tbody></table>
    <p>Cost to honest vendors: on 90 days of normal synthetic invoices, automation was ${(off.automation_rate * 100).toFixed(1)}% without this protection and ${(on.automation_rate * 100).toFixed(1)}% with it, with ${on.alarms} false alarms. Reproduce with <code>clearledger redteam</code>.</p>`;
}

$("#knob").oninput = drawKnob;
const attack = () => run(async () => {
  S = await api("/api/heist/attack", { trick: trick.id, vendor_id: $("#vendor").value, amount: trick.knob ? Number($("#knob").value) : null });
  latest = fresh = S.attempts[0].id;
}, "Sending your fake bill. ClearLedger is checking its memory in Hindsight, which can take about 15 seconds…");
$("#plan").onsubmit = (ev) => { ev.preventDefault(); attack(); };
$("#reset").onclick = () => run(async () => { S = await api("/api/heist/reset", {}); latest = null; round += 1; failed.clear(); for (const id in words) delete words[id]; }, "Clearing the arena's memory…");

ensureSignedIn().then(() => api("/api/heist")).then((s) => { S = s; drawTricks(); draw(); drawBenchmark(s.benchmark); $("#go").disabled = $("#reset").disabled = false; })
  .catch((err) => { $("#result").textContent = "Could not reach the server: " + err.message; });
