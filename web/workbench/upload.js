// Upload: real document -> read -> match -> recall -> decide

async function openUpload() {
  $("#upload").classList.remove("hidden");
  setStage(null);
  $("#up-error").classList.add("hidden");
  const samples = await api("/api/samples").catch(() => []);
  $("#samples").innerHTML = samples.map((s) => `
    <li><a href="/api/samples/${encodeURIComponent(s.invoice_id)}.pdf" download>
      <svg viewBox="0 0 16 16" width="13" height="13"><path d="M8 2v8M4.5 6.5L8 10l3.5-3.5M2.5 13.5h11" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
      <b>${esc(s.vendor)}</b></a><span class="muted">${esc(s.invoice_number)} · ${rs(s.total)}</span>
      <span class="hint ${s.hint === "clean" ? "" : "has"}">${esc(s.hint === "clean" ? "no problems" : s.hint.split(", ").map(plain).join(", "))}</span>
      <a class="tamper" href="/api/samples/${encodeURIComponent(s.invoice_id)}.pdf?overcharge=true" download title="Same invoice with every rate raised 3%, GST and totals recomputed">+3% copy</a></li>`).join("")
    || `<li class="muted">The mailroom is empty: every invoice has been processed.</li>`;
}

function setStage(name, state = "run") {
  const order = ["read", "match", "recall", "decide"];
  const at = order.indexOf(name);
  document.querySelectorAll("#pipeline li").forEach((li, i) => {
    li.className = name === null ? "" : i < at ? "ok" : i === at ? state : "";
  });
}

async function uploadFile(file) {
  if (!file) return;
  $("#up-error").classList.add("hidden");
  $("#drop").classList.add("busy");
  setStage("read");
  const call = fetch("/api/invoices/upload", { method: "POST", body: file })
    .then(async (r) => ({ ok: r.ok, body: await r.json().catch(() => ({})) }));
  // the server does all four steps in one call; walk the pipeline so people see them
  for (const s of ["match", "recall", "decide"]) { await sleep(520); setStage(s); }
  const res = await call;
  $("#drop").classList.remove("busy");
  if (!res.ok) {
    setStage("read", "fail");
    $("#up-error").textContent = res.body.detail || "Upload failed";
    $("#up-error").classList.remove("hidden");
    return;
  }
  setStage("done");
  document.querySelectorAll("#pipeline li").forEach((li) => (li.className = "ok"));
  await sleep(450);
  $("#upload").classList.add("hidden");
  await refresh();
  selected = res.body.invoice_id;
  renderInbox();
  $("#case").innerHTML = caseHtml(res.body).replace('<div class="case-head">',
    `<div class="uploaded-banner">Uploaded document · read by <b>${esc(res.body.read_by)}</b> · matched, recalled and decided in one pass</div><div class="case-head">`);
  wireCase(res.body);
}

$("#btn-upload").onclick = openUpload;
$("#upload").onclick = (ev) => { if (ev.target.id === "upload" || ev.target.classList.contains("modal-x")) $("#upload").classList.add("hidden"); };
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape") return;
  $("#upload").classList.add("hidden");
  $("#story-end").classList.add("hidden");
  if (story) { story.stopped = true; story.next?.(); }
});
$("#file").onchange = (ev) => uploadFile(ev.target.files[0]);
$("#drop").ondragover = (ev) => { ev.preventDefault(); $("#drop").classList.add("over"); };
$("#drop").ondragleave = () => $("#drop").classList.remove("over");
$("#drop").ondrop = (ev) => { ev.preventDefault(); $("#drop").classList.remove("over"); uploadFile(ev.dataTransfer.files[0]); };
