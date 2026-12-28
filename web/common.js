// Helpers shared by every page. Loaded first; plain scripts, no build step.
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const rs = (n) => "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const pct = (x) => Math.round(x * 100) + "%";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// The API's codes in words for someone who is not an accountant.
const WORDS = {
  PRICE_VARIANCE: "Price too high", QTY_MISMATCH: "More billed than received", FREIGHT_CHARGE: "Delivery charge",
  TAX_RATE_MISMATCH: "Wrong GST", GSTIN_MISMATCH: "Different GSTIN", DUPLICATE: "Duplicate invoice",
  NOVEL: "never seen before", LOW_EVIDENCE: "too few past cases", CONFLICTING_PRECEDENTS: "past decisions disagree",
  STALE_PRECEDENTS: "contract has changed", OUTSIDE_LEARNED_RANGE: "more than a person approved", DRIFT: "price keeps rising",
  ABOVE_PRICE_LIMIT: "too far above the agreed price",
  ABOVE_LIMIT: "too much money at stake", MEMORY_DOWN: "memory unavailable", KNOWN_FRAUD: "known trick", BACKDATED: "dated before the new contract",
};
const plain = (code) => WORDS[code] || code.replaceAll("_", " ").toLowerCase();

// Put HTML on the page. The security policy blocks inline styles in it, so a style that is
// worked out here goes in data-css="..." and is applied by script, which the policy allows.
function render(target, html) {
  target.innerHTML = html;
  for (const el of target.querySelectorAll("[data-css]")) el.style.cssText = el.dataset.css;
}

// GET without a body, POST with one. Throws an Error whose message can be shown.
async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && path !== "/api/session") location.reload();  // signed out meanwhile
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That did not work. Try again.");
  return data;
}
