// Vendor dossier: what memory knows, built from recall + mental model
const OUTCOME_CLASS = { APPROVE: "ok", HOLD: "hold", DISPUTE: "bad", BLOCK: "bad" };

async function openDossier(vendorId) {
  selected = null; renderInbox();
  $("#ask-vendor").value = vendorId;
  $("#case").innerHTML = `<div class="dossier loading"><p class="muted">Recalling everything about this vendor…</p></div>`;
  let d;
  try { d = await api(`/api/vendors/${encodeURIComponent(vendorId)}/dossier`); }
  catch (err) { $("#case").innerHTML = `<div class="dossier"><p class="up-error">${esc(err.message)}</p></div>`; return; }
  const t = d.totals;
  const types = d.types.map((ty) => `
    <div class="dtype">
      <div class="dtype-head">
        <div><b>${esc(ty.exception_type.replaceAll("_", " ").toLowerCase())}</b>
          <span class="muted">${ty.count} decisions</span></div>
        <span class="status ${ty.status}">${ty.status === "autonomous" ? "✦ agent handles this" : "still learning"}</span>
      </div>
      <div class="share"><div style="width:${pct(ty.agent_share)}"></div></div>
      <div class="muted small">${pct(ty.agent_share)} decided by the agent · ${Object.entries(ty.outcomes).map(([k, v]) => `${v} ${k.toLowerCase()}`).join(" · ")}</div>
      <div class="dots">${ty.decisions.map((x, i) => `<span class="dot ${OUTCOME_CLASS[x.resolution]} ${x.decided_by === "ClearLedger agent" ? "agent" : "human"} ${x.stale ? "stale" : ""}" style="animation-delay:${i * 18}ms"
        title="${esc(`${x.date} · ${x.invoice_number} · ${x.resolution} by ${x.decided_by}${x.variance_pct != null ? ` · ${x.variance_pct.toFixed(2)}%` : ""} · contract v${x.contract_version}${x.stale ? " (outdated)" : ""}\n${x.note}`)}"></span>`).join("")}</div>
      ${ty.habit ? `<blockquote>“${esc(ty.habit)}”<cite>the latest human reason the agent imitates</cite></blockquote>` : ""}
    </div>`).join("");
  const contracts = d.contracts.map((c) => `<li><b>v${c.version}</b> from ${c.effective_from}${c.freight_included ? " · freight included" : ""}<div class="muted small">${esc(c.notes)}</div></li>`).join("");
  $("#case").innerHTML = `
    <div class="dossier">
      <p class="eyebrow">Vendor dossier · as of ${d.as_of}</p>
      <div class="case-head"><div><h2>${esc(d.vendor.name)}</h2>
        <div class="meta">GSTIN ${esc(d.vendor.gstin)} · ${esc(d.vendor.state)} · ${esc(d.vendor.category)} · built live from Hindsight recall, nothing cached</div></div></div>
      <div class="dstats">
        <div><span>${t.decisions}</span><label>decisions remembered</label></div>
        <div><span>${t.decisions ? pct(t.by_agent / t.decisions) : "0%"}</span><label>made by the agent</label></div>
        <div><span>${rs(t.rupees_at_risk)}</span><label>variance reviewed</label></div>
        <div><span>${t.clerks.length}</span><label>clerks taught it</label></div>
      </div>
      ${d.types.length ? `<div class="legend small muted"><span class="dot ok"></span>approve <span class="dot hold"></span>hold <span class="dot bad"></span>dispute/block <span class="dot ok agent"></span>agent (ringed) <span class="dot ok stale"></span>outdated contract</div>${types}`
        : `<p class="muted">Nothing remembered yet. Process some of this vendor's invoices first.</p>`}
      <div class="dgrid">
        <div><h3>Contract history</h3><ul class="contracts">${contracts || "<li class='muted'>No contract yet</li>"}</ul></div>
        <div><h3>Playbook <span class="muted small">Hindsight mental model</span></h3><div id="playbook" class="answer thinking">Asking Hindsight for the playbook…</div></div>
      </div>
    </div>`;
  api(`/api/vendors/${encodeURIComponent(vendorId)}/playbook`)
    .then((r) => { $("#playbook").textContent = r.text; })
    .catch((err) => { $("#playbook").textContent = err.message; })
    .finally(() => $("#playbook")?.classList.remove("thinking"));
}

$("#btn-dossier").onclick = () => openDossier($("#ask-vendor").value);
