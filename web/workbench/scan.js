// Photos and scans: a person checks what was read before the agent sees it.
const HEADER_FIELDS = [
  ["vendor_gstin", "Vendor GSTIN"], ["invoice_number", "Invoice number"],
  ["invoice_date", "Invoice date"], ["po_number", "Your order (PO) number"],
];
const MONEY_FIELDS = [["freight", "Delivery"], ["cgst", "CGST"], ["sgst", "SGST"], ["igst", "IGST"], ["grand_total", "Total"]];
const LINE_FIELDS = [["description", "Item"], ["hsn", "HSN"], ["qty", "Qty"], ["unit_price", "Rate"], ["gst_rate", "GST %"]];
const DOUBT = "Please check this against the picture";
let pictureUrl = null;

// Phone photos are often over the 5 MB limit; 2200 pixels is all the reader uses.
async function shrinkPhoto(file) {
  const picture = await createImageBitmap(file, { imageOrientation: "from-image" }).catch(() => null);
  if (!picture) return file;  // let the server explain what is wrong with it
  const scale = Math.min(1, 2200 / Math.max(picture.width, picture.height));
  const readable = ["image/jpeg", "image/png", "image/webp"].includes(file.type);  // iPhones may send HEIC
  if (readable && scale === 1 && file.size < 1.5e6) return file;
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(picture.width * scale);
  canvas.height = Math.round(picture.height * scale);
  canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
  return new Promise((done) => canvas.toBlob((blob) => done(blob || file), "image/jpeg", 0.9));
}

function openReading({ fields, doubts }, picture) {
  setStage("match", "");
  const unsure = new Set(doubts);
  const input = (name, value, type, doubt) => `<input name="${name}" type="${type}" value="${esc(value)}" required
    ${type === "number" ? 'step="any" min="0"' : 'maxlength="200"'} class="${doubt ? "doubt" : ""}" ${doubt ? `title="${DOUBT}"` : ""} />`;
  const lines = fields.lines.length ? fields.lines : [{ description: "", hsn: "", qty: "", unit_price: "", gst_rate: "" }];
  const line = (li) => `<tr>${LINE_FIELDS.map(([k, label], i) =>
    `<td><span class="sr">${label}</span>${input(k, li[k], i < 2 ? "text" : "number", unsure.has("lines"))}</td>`).join("")}
    <td><button type="button" class="ghost icon drop-line" aria-label="Remove this line">×</button></td></tr>`;
  if (picture) pictureUrl = URL.createObjectURL(picture);
  $("#reading").innerHTML = `
    <h3>Is this right?</h3>
    <p class="muted">${unsure.size ? (picture ? "Compare it with the picture. The highlighted fields were hard to read." : "Compare it with your document. Please complete the highlighted fields.") : "Everything read clearly. Have a quick look before the agent decides."}</p>
    ${pictureUrl ? `<a class="paper" href="${pictureUrl}" target="_blank" rel="noopener"><img src="${pictureUrl}" alt="The invoice you uploaded. Opens full size." /></a>` : ""}
    <form id="reading-form">
      <div class="fields">
        <label>Vendor<select name="vendor_name" class="${fields.vendor_name ? "" : "doubt"}" required><option value="">Choose…</option>${state.vendors.map((v) =>
          `<option ${v.name === fields.vendor_name ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select></label>
        ${HEADER_FIELDS.map(([k, label]) => `<label>${label}${input(k, fields[k], k === "invoice_date" ? "date" : "text", unsure.has(k))}</label>`).join("")}
      </div>
      <div class="lines-edit"><table><thead><tr>${LINE_FIELDS.map(([, label]) => `<th>${label}</th>`).join("")}<th></th></tr></thead><tbody>${lines.map(line).join("")}</tbody></table></div>
      <button type="button" class="ghost" id="add-line">Add a line</button>
      <div class="fields money">${MONEY_FIELDS.map(([k, label]) => `<label>${label}${input(k, fields[k], "number", unsure.has("amounts"))}</label>`).join("")}</div>
      <div class="reading-end"><button class="primary">Looks right, let the agent decide</button><span class="muted" id="adds-up"></span></div>
    </form>`;
  $("#reading").hidden = false;
  $("#drop").hidden = $("#samples-box").hidden = true;
  const form = $("#reading-form");
  $("#add-line").onclick = () => { form.querySelector("tbody").insertAdjacentHTML("beforeend", line({ description: "", hsn: "", qty: "", unit_price: "", gst_rate: "" })); };
  form.onclick = (ev) => {
    if (ev.target.closest(".drop-line") && form.querySelectorAll("tbody tr").length > 1) { ev.target.closest("tr").remove(); showSum(form); }
  };
  form.oninput = (ev) => { ev.target.classList.remove("doubt"); showSum(form); };
  form.onsubmit = (ev) => { ev.preventDefault(); confirmReading(form); };
  showSum(form);
}

function closeReading() {
  if (pictureUrl) URL.revokeObjectURL(pictureUrl);
  pictureUrl = null;
  $("#reading").hidden = true;
  $("#reading").innerHTML = "";
  $("#drop").hidden = $("#samples-box").hidden = false;
}

function readingOf(form) {
  const value = (el) => (el.type === "number" ? Number(el.value) : el.value.trim());
  const named = (box) => Object.fromEntries([...box.querySelectorAll("[name]")].map((el) => [el.name, value(el)]));
  const invoice = {};
  for (const box of form.querySelectorAll(".fields")) Object.assign(invoice, named(box));
  invoice.lines = [...form.querySelectorAll("tbody tr")].map(named);
  return invoice;
}

function showSum(form) {
  const inv = readingOf(form);
  const sum = inv.lines.reduce((s, li) => s + li.qty * li.unit_price, 0) + inv.freight + inv.cgst + inv.sgst + inv.igst;
  const off = Math.abs(sum - inv.grand_total) > Math.max(2, 0.001 * inv.grand_total);
  $("#adds-up").textContent = off ? `The parts add up to ${rs(sum)}, but the total says ${rs(inv.grand_total)}.` : "The amounts add up.";
  $("#adds-up").classList.toggle("off", off);
}

async function confirmReading(form) {
  const button = form.querySelector(".primary");
  button.disabled = true;
  showUploadError("");
  try { await showDecision(await api("/api/invoices/confirm", readingOf(form))); }
  catch (err) { showUploadError(err.message); $("#up-error").scrollIntoView({ block: "center" }); }
  finally { button.disabled = false; }
}
