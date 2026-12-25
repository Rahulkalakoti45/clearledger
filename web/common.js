// Helpers shared by every page. Loaded first; plain scripts, no build step.
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const rs = (n) => "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const pct = (x) => Math.round(x * 100) + "%";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// GET without a body, POST with one. Throws an Error whose message can be shown.
async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That did not work. Try again.");
  return data;
}
