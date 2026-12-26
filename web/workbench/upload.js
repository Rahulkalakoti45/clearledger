// Upload: real document -> read -> match -> recall -> decide

async function openUpload() {
  $("#upload").classList.remove("hidden");
  setStage(null);
  showUploadError("");
  closeReading();
  const samples = await api("/api/samples").catch(() => []);
  $("#samples").innerHTML = samples.map((s) => `
    <li><a href="/api/samples/${encodeURIComponent(s.invoice_id)}.pdf" download>
      <svg viewBox="0 0 16 16" width="13" height="13"><path d="M8 2v8M4.5 6.5L8 10l3.5-3.5M2.5 13.5h11" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
      <b>${esc(s.vendor)}</b></a><span class="muted">${esc(s.invoice_number)} · ${rs(s.total)}</span>
      <span class="hint ${s.hint === "clean" ? "" : "has"}">${esc(s.hint === "clean" ? "no problems" : s.hint.split(", ").map(plain).join(", "))}</span>
      <a class="photo" href="/api/samples/${encodeURIComponent(s.invoice_id)}.jpg" download title="The same invoice as a phone photo, tilted and in shadow">photo</a>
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
  showUploadError("");
  closeReading();
  $("#drop").classList.add("busy");
  setStage("read");
  try {
    const picture = file.type.startsWith("image/");
    const body = picture ? await shrinkPhoto(file) : file;
    const result = await send("/api/invoices/upload", body);
    if (result.reading) { openReading(result.reading, picture ? body : null); return; }
    await showDecision(result);
  } catch (err) {
    setStage("read", "fail");
    showUploadError(err.message);
  } finally {
    $("#drop").classList.remove("busy");
    $("#file").value = "";  // so that choosing the same file again works
  }
}

async function send(path, body) {
  const res = await fetch(path, { method: "POST", body });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Upload failed. Please try again.");
  return data;
}

// The server matched, recalled and decided in one call; walk the steps so people see them.
async function showDecision(result) {
  for (const s of ["match", "recall", "decide"]) { setStage(s); await sleep(420); }
  setStage("done");
  document.querySelectorAll("#pipeline li").forEach((li) => (li.className = "ok"));
  await sleep(450);
  $("#upload").classList.add("hidden");
  closeReading();
  await refresh();
  selected = result.invoice_id;
  renderInbox();
  $("#case").innerHTML = caseHtml(result).replace('<div class="case-head">',
    `<div class="uploaded-banner">Uploaded document, read from: <b>${esc(result.read_by)}</b></div><div class="case-head">`);
  wireCase(result);
}

function showUploadError(message) {
  $("#up-error").textContent = message;
  $("#up-error").classList.toggle("hidden", !message);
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
