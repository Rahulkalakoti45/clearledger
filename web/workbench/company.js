// A company's own vendors, orders and contracts, from Excel or CSV.

function openCompany() {
  $("#menu").open = false;
  const allowed = state.own_data || me;
  $("#co-allowed").hidden = !allowed;
  $("#co-shared").hidden = allowed;
  $("#co-again").hidden = !state.company;
  $("#co-first").hidden = state.company;
  $("#co-where").textContent = whereItGoes();
  showCompanyResult("", "");
  $("#company").classList.remove("hidden");
}

function whereItGoes() {
  const out = [];
  if (state.memory === "hindsight") out.push("your decisions, with vendor names and amounts, go to Hindsight");
  if (state.llm) out.push("the text of each bill goes to Groq to be read");
  if (state.band) out.push("bills that need a person are posted to Band");
  return (out.length ? `Leaves this program: ${out.join("; ")}.` : "Nothing leaves this program.")
    + " Your lists and bills are not saved: closing the program clears them.";
}

function showCompanyResult(error, done) {
  $("#co-error").textContent = error;
  $("#co-error").classList.toggle("hidden", !error);
  $("#co-done").classList.toggle("hidden", !done);
  $("#co-drop").hidden = !!done;
  if (done) $("#co-done").innerHTML = done;
}

const asBase64 = (file) => new Promise((done, fail) => {
  const reader = new FileReader();
  reader.onload = () => done(reader.result.split(",")[1] || "");
  reader.onerror = () => fail(new Error(`${file.name} could not be opened.`));
  reader.readAsDataURL(file);
});

async function loadCompany(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  showCompanyResult("", "");
  $("#co-drop").classList.add("busy");
  try {
    if (files.reduce((sum, f) => sum + f.size, 0) > 3.5e6) throw new Error("These files are too large. The limit is 3.5 MB together.");
    const body = await Promise.all(files.map(async (f) => ({ name: f.name.slice(0, 200), content: await asBase64(f) })));
    let r = await api("/api/company", { files: body });
    if (r.report) { closeCompany(); showPast(r, body); return; }
    if (r.confirm) {
      if (!confirm(r.confirm)) return;
      r = await api("/api/company", { files: body, keep: true });
    }
    const some = (n, word) => `<b>${n}</b> ${word}${n === 1 ? "" : "s"}`;
    showCompanyResult("", `<h3>Ready</h3><p>${some(r.vendors, "vendor")}, ${some(r.orders, "order")}, ${some(r.contracts, "contract")}.</p>
      ${r.notes.map((n) => `<p class="stale-note">${esc(n)}</p>`).join("")}
      <button class="primary" id="co-go">Drop the first bill</button>`);
    $("#co-go").onclick = () => { location.href = "/app?upload"; };
  } catch (err) {
    showCompanyResult(err.message, "");
  } finally {
    $("#co-drop").classList.remove("busy");
    $("#co-file").value = "";
  }
}

const companyDrop = $("#co-drop");
$("#btn-company").onclick = openCompany;
$("#company").onclick = (ev) => { if (ev.target.id === "company" || ev.target.classList.contains("modal-x")) closeCompany(); };
$("#co-file").onchange = (ev) => loadCompany(ev.target.files);
companyDrop.ondragover = (ev) => { ev.preventDefault(); companyDrop.classList.add("over"); };
companyDrop.ondragleave = () => companyDrop.classList.remove("over");
companyDrop.ondrop = (ev) => { ev.preventDefault(); companyDrop.classList.remove("over"); loadCompany(ev.dataTransfer.files); };
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeCompany(); });

function closeCompany() {
  if ($("#company").classList.contains("hidden")) return;
  $("#company").classList.add("hidden");
  if (!$("#co-done").classList.contains("hidden")) location.href = "/app";  // the desk has changed
}
