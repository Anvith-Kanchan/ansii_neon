const state = {
  token: localStorage.getItem("claimlens_token") || null,
  user: JSON.parse(localStorage.getItem("claimlens_user") || "null"),
  currentClaimId: null,
  currentClaimDetail: null,
  activeDetailTab: "documents",
  currency: "₹",
};

function esc(str) {
  if (str === null || str === undefined) return "";
  return String(str).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function money(val) {
  if (val === null || val === undefined || isNaN(Number(val))) return "—";
  return `${state.currency}${Number(val).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function toast(msg, type = "info") {
  const c = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  c.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function api(path, options = {}) {
  const headers = options.headers || {};
  if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.json);
    delete options.json;
  }
  const resp = await fetch(path, { ...options, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (resp.status === 401 && state.token) logout();
    throw new Error(data.detail || `Request failed (${resp.status})`);
  }
  return data;
}

function statusBadge(status) {
  const s = (status || "").toUpperCase();
  const map = {
    DISCREPANCY_FLAGGED: "badge-danger",
    POTENTIALLY_CONTESTABLE: "badge-danger",
    EXCLUDED: "badge-danger",
    INSUFFICIENTLY_EXPLAINED: "badge-warn",
    REQUIRES_DOCUMENTATION: "badge-warn",
    NEEDS_HUMAN_REVIEW: "badge-warn",
    REQUIRES_REVIEW: "badge-warn",
    PARTIALLY_COVERED: "badge-warn",
    NEEDS_INFO: "badge-warn",
    GRIEVANCE_DRAFTED: "badge-info",
    GRIEVANCE_SUBMITTED: "badge-info",
    ESTIMATED: "badge-info",
    ASSUMPTION: "badge-info",
    CONFIRMED: "badge-success",
    COVERED: "badge-success",
    ALIGNED_WITH_POLICY: "badge-success",
    SETTLEMENT_VERIFIED: "badge-success",
    CLOSED_UPHELD: "badge-success",
    SATISFIED: "badge-success",
  };
  return `<span class="badge ${map[s] || "badge-neutral"}">${esc(s.replace(/_/g, " "))}</span>`;
}

function switchAuthTab(tab) {
  document.getElementById("tab-login").classList.toggle("active", tab === "login");
  document.getElementById("tab-register").classList.toggle("active", tab === "register");
  document.getElementById("login-form").classList.toggle("hidden", tab !== "login");
  document.getElementById("register-form").classList.toggle("hidden", tab !== "register");
}

async function initAuthScreen() {
  try {
    const h = await api("/api/health");
    const list = document.getElementById("demo-accounts-list");
    list.innerHTML = (h.demo_accounts || []).map((a) => `
      <button type="button" class="demo-btn" onclick="quickLogin('${esc(a.email)}', '${esc(a.password)}')">
        <div>
          <strong>${esc(a.label)}</strong><br/>
          <span class="small-text">${esc(a.email)}</span>
        </div>
        ${statusBadge(a.role)}
      </button>
    `).join("");
    const aiPill = document.getElementById("ai-mode-pill");
    if (aiPill) aiPill.textContent = h.ai_enabled ? `AI: ${h.ai_provider} + Rules` : "Engine: Deterministic Rules";
  } catch (e) {
    console.error(e);
  }
}

async function quickLogin(email, password) {
  document.getElementById("login-email").value = email;
  document.getElementById("login-password").value = password;
  await doLogin(email, password);
}

async function handleLogin(ev) {
  ev.preventDefault();
  await doLogin(document.getElementById("login-email").value, document.getElementById("login-password").value);
}

async function doLogin(email, password) {
  try {
    const res = await api("/api/auth/login", { method: "POST", json: { email, password } });
    setSession(res.access_token, res.user);
    toast(`Welcome back, ${res.user.full_name}`, "success");
    enterApp();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function handleRegister(ev) {
  ev.preventDefault();
  try {
    const res = await api("/api/auth/register", {
      method: "POST",
      json: {
        full_name: document.getElementById("reg-name").value,
        email: document.getElementById("reg-email").value,
        password: document.getElementById("reg-password").value,
        role: document.getElementById("reg-role").value,
      },
    });
    setSession(res.access_token, res.user);
    toast("Account created successfully!", "success");
    enterApp();
  } catch (e) {
    toast(e.message, "error");
  }
}

function setSession(token, user) {
  state.token = token;
  state.user = user;
  localStorage.setItem("claimlens_token", token);
  localStorage.setItem("claimlens_user", JSON.stringify(user));
}

function logout() {
  state.token = null;
  state.user = null;
  localStorage.removeItem("claimlens_token");
  localStorage.removeItem("claimlens_user");
  document.getElementById("app-view").classList.add("hidden");
  document.getElementById("auth-view").classList.remove("hidden");
}

function enterApp() {
  document.getElementById("auth-view").classList.add("hidden");
  document.getElementById("app-view").classList.remove("hidden");
  document.getElementById("user-display-name").textContent = state.user.full_name;
  document.getElementById("user-display-email").textContent = state.user.email;
  document.getElementById("sidebar-role-badge").textContent = state.user.role === "reviewer" ? "Claims Reviewer" : "Policyholder";
  document.getElementById("nav-audit").classList.toggle("hidden", state.user.role !== "reviewer");
  document.getElementById("dashboard-heading").textContent =
    state.user.role === "reviewer" ? "Claims Reviewer Audit Queue" : "My Health Insurance Claims";
  showMainSection("dashboard");
}

function showMainSection(section) {
  ["dashboard", "new-claim", "claim-detail", "audit", "samples"].forEach((s) => {
    document.getElementById(`section-${s}`).classList.toggle("hidden", s !== section);
  });
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.section === section));
  if (section === "dashboard") loadDashboard();
  if (section === "audit") loadAuditLogs();
  if (section === "samples") loadSamplePdfs();
}

async function loadDashboard() {
  try {
    const filter = document.getElementById("status-filter")?.value || "";
    const data = await api("/api/dashboard");
    state.currency = data.currency_symbol || "₹";
    const claims = filter ? data.claims.filter((c) => c.status === filter) : data.claims;

    document.getElementById("kpi-grid").innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Active Claims</div><div class="kpi-value">${data.total_claims}</div><div class="kpi-sub">${data.attention_count} requiring attention</div></div>
      <div class="kpi-card"><div class="kpi-label">Total Billed</div><div class="kpi-value">${money(data.total_submitted_amount)}</div><div class="kpi-sub">Itemised hospital bills</div></div>
      <div class="kpi-card highlight-success"><div class="kpi-label">Policy-Grounded Estimate</div><div class="kpi-value">${money(data.total_estimated_payout)}</div><div class="kpi-sub">Deterministic insurer payable</div></div>
      <div class="kpi-card"><div class="kpi-label">Actual Insurer Settlement</div><div class="kpi-value">${money(data.total_actual_settlement)}</div><div class="kpi-sub">Approved across settled claims</div></div>
      <div class="kpi-card highlight-danger"><div class="kpi-label">Contestable Discrepancies</div><div class="kpi-value">${money(data.total_contestable_discrepancy)}</div><div class="kpi-sub">Warranting review / reassessment</div></div>
    `;

    const wrap = document.getElementById("claims-table-wrap");
    if (!claims.length) {
      wrap.innerHTML = `<p class="muted">No claims found. Click <strong>+ Start New Claim</strong> to create your first claim dossier.</p>`;
      return;
    }
    wrap.innerHTML = `
      <table>
        <thead>
          <tr>
            <th>Claim # / Patient</th><th>Insurer &amp; Policy</th><th>Status</th>
            <th class="num">Billed</th><th class="num">Est. Payout</th><th class="num">Actual</th><th class="num">Contestable</th><th>Action</th>
          </tr>
        </thead>
        <tbody>
          ${claims.map((c) => `
            <tr class="clickable" onclick="openClaim('${esc(c.id)}')">
              <td><strong>${esc(c.claim_number)}</strong><br/><span class="small-text">${esc(c.patient_name)} · ${esc(c.hospital_name)}</span></td>
              <td>${esc(c.insurer_name)}<br/><span class="small-text">${esc(c.policy_number)}</span></td>
              <td>${statusBadge(c.status)}<br/><span class="small-text">${c.document_count} doc(s)</span></td>
              <td class="num">${money(c.total_billed)}</td>
              <td class="num">${money(c.estimated_insurer_payout)}</td>
              <td class="num">${money(c.actual_insurer_payout)}</td>
              <td class="num" style="color:${(c.discrepancy_amount || 0) > 0 ? "var(--danger)" : "inherit"};font-weight:700;">${money(c.discrepancy_amount)}</td>
              <td><button class="btn btn-outline btn-sm" onclick="event.stopPropagation(); openClaim('${esc(c.id)}')">Inspect →</button></td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;
  } catch (e) {
    toast(e.message, "error");
  }
}

async function handleCreateClaim(ev) {
  ev.preventDefault();
  const fd = new FormData(ev.target);
  const payload = Object.fromEntries(fd.entries());
  Object.keys(payload).forEach((k) => { if (!payload[k]) delete payload[k]; });
  try {
    const res = await api("/api/claims", { method: "POST", json: payload });
    ev.target.reset();
    toast("Claim dossier created! Now upload your Policy & Hospital Bill.", "success");
    openClaim(res.claim.id);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function openClaim(claimId) {
  try {
    state.currentClaimId = claimId;
    const detail = await api(`/api/claims/${claimId}`);
    state.currentClaimDetail = detail;
    state.currency = detail.currency_symbol || "₹";
    renderClaimDetailHeader();
    showMainSection("claim-detail");
    switchDetailTab(state.activeDetailTab || "documents");
  } catch (e) {
    toast(e.message, "error");
  }
}

function renderClaimDetailHeader() {
  const d = state.currentClaimDetail;
  const c = d.claim;
  document.getElementById("detail-title").textContent = `${c.claim_number} — ${c.patient_name}`;
  document.getElementById("detail-meta").textContent =
    `${c.insurer_name} | Policy: ${c.policy_number} | Hospital: ${c.hospital_name} | Diagnosis: ${c.diagnosis || "Pending"} | Stay: ${c.admission_date || "?"} to ${c.discharge_date || "?"}`;
  document.getElementById("detail-status-badge").outerHTML = `<span id="detail-status-badge">${statusBadge(c.status)}</span>`;

  document.getElementById("detail-kpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Hospital Billed</div><div class="kpi-value">${money(c.total_billed)}</div><div class="kpi-sub">${d.bill_items.length} extracted line items</div></div>
    <div class="kpi-card highlight-success"><div class="kpi-label">Estimated Insurer Payout</div><div class="kpi-value">${money(c.estimated_insurer_payout)}</div><div class="kpi-sub">Deterministic calculation</div></div>
    <div class="kpi-card"><div class="kpi-label">Est. Out-of-Pocket</div><div class="kpi-value">${money(c.estimated_customer_liability)}</div><div class="kpi-sub">Exclusions + caps + copay</div></div>
    <div class="kpi-card"><div class="kpi-label">Actual Settlement</div><div class="kpi-value">${money(c.actual_insurer_payout)}</div><div class="kpi-sub">From insurer letter</div></div>
    <div class="kpi-card ${(c.discrepancy_amount || 0) > 0 ? "highlight-danger" : ""}"><div class="kpi-label">Contestable Discrepancy</div><div class="kpi-value">${money(c.discrepancy_amount)}</div><div class="kpi-sub">${c.discrepancy_count || 0} item(s) flagged</div></div>
  `;
}

function switchDetailTab(tab) {
  state.activeDetailTab = tab;
  document.querySelectorAll(".wtab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  const body = document.getElementById("detail-tab-body");
  if (tab === "documents") body.innerHTML = renderDocumentsTab();
  else if (tab === "coverage") body.innerHTML = renderCoverageTab();
  else if (tab === "estimation") body.innerHTML = renderEstimationTab();
  else if (tab === "verification") body.innerHTML = renderVerificationTab();
  else if (tab === "grievance") body.innerHTML = renderGrievanceTab();
  else if (tab === "timeline") body.innerHTML = renderTimelineTab();
}

function renderDocumentsTab() {
  const d = state.currentClaimDetail;
  return `
    <div class="two-col">
      <div class="card">
        <h3>Upload &amp; Extract Claim Document</h3>
        <p class="small-text">Supports PDF and text documents. Uploading a Policy + Hospital Bill automatically runs coverage analysis &amp; deterministic payout estimation.</p>
        <form onsubmit="handleDocUpload(event)">
          <label>Document Type
            <select id="upload-doc-type" required>
              <option value="policy">Health Insurance Policy Document</option>
              <option value="hospital_bill">Itemised Hospital Bill</option>
              <option value="discharge_summary">Hospital Discharge Summary</option>
              <option value="settlement_statement">Insurer Settlement Statement</option>
              <option value="deduction_letter">Insurer Deduction / Rejection Letter</option>
              <option value="pre_auth">Pre-Authorisation Approval</option>
              <option value="supporting_evidence">Supporting Evidence (Implant Invoice / Renewal Cert)</option>
            </select>
          </label>
          <label>Select File (PDF or TXT, max 15 MB)
            <input id="upload-file" type="file" accept=".pdf,.txt,.csv" required />
          </label>
          <button type="submit" class="btn btn-primary">Upload &amp; Run Intelligence Pipeline</button>
        </form>
      </div>

      <div class="card">
        <h3>Uploaded Claim Dossier (${d.documents.length} Files)</h3>
        ${d.documents.length ? d.documents.map((doc) => `
          <div class="timeline-item">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <strong>${esc(doc.filename)}</strong>
              ${statusBadge(doc.extraction_status)}
            </div>
            <div class="small-text">
              Type: <strong>${esc(doc.doc_type)}</strong> · Pages: ${doc.page_count} · Confidence: ${Math.round((doc.extraction_confidence || 0) * 100)}% · SHA-256: ${esc((doc.sha256 || "").slice(0, 12))}…
            </div>
            ${doc.ocr_required ? `<div class="callout callout-warn" style="margin-top:6px;padding:6px 10px;">⚠️ Low extractable text detected — OCR / manual verification advised.</div>` : ""}
            ${(doc.warnings || []).map((w) => `<div class="small-text" style="color:var(--warn);">• ${esc(w)}</div>`).join("")}
          </div>
        `).join("") : `<p class="muted">No documents uploaded yet.</p>`}
      </div>
    </div>

    <div class="card">
      <h3>Extracted Policy Clauses (${d.policy_clauses.length})</h3>
      ${d.policy_clauses.length ? `
        <div class="table-wrap"><table>
          <thead><tr><th>Clause</th><th>Category</th><th>Page</th><th>Verbatim Policy Excerpt &amp; Structured Rule</th></tr></thead>
          <tbody>
            ${d.policy_clauses.map((c) => `
              <tr>
                <td><strong>${esc(c.clause_code)}</strong><br/>${statusBadge(c.confidence)}</td>
                <td>${esc(c.title)}</td>
                <td>Pg ${c.page_number}</td>
                <td>
                  <div class="quote-box">"${esc(c.verbatim_excerpt)}"</div>
                  <div class="small-text" style="margin-top:4px;">Parsed: <code>${esc(JSON.stringify(c.structured_value))}</code></div>
                </td>
              </tr>
            `).join("")}
          </tbody>
        </table></div>
      ` : `<p class="muted">Upload a Health Insurance Policy PDF to extract traceable policy clauses.</p>`}
    </div>
  `;
}

function renderCoverageTab() {
  const cov = state.currentClaimDetail.coverage_analysis;
  if (!cov) return `<div class="card"><p class="muted">Upload a Policy PDF and Itemised Hospital Bill to generate the clause-traceable coverage analysis.</p></div>`;
  const p = cov.policy_parameters;
  const ep = cov.epistemic_summary;
  return `
    ${cov.missing_documents.length ? `
      <div class="callout callout-warn">
        <strong>Missing / Recommended Evidence (${cov.missing_documents.length}):</strong>
        <ul style="margin:6px 0 0;padding-left:18px;">
          ${cov.missing_documents.map((m) => `<li><strong>${esc(m.doc_type)}</strong> [${esc(m.severity)}]: ${esc(m.reason)}</li>`).join("")}
        </ul>
      </div>
    ` : ""}

    <div class="card">
      <div class="card-header">
        <h3>Policy Rules &amp; Epistemic Certainty Summary</h3>
        <div>
          <span class="badge badge-success">Confirmed: ${ep.confirmed}</span>
          <span class="badge badge-info">Assumptions: ${ep.assumptions}</span>
          <span class="badge badge-warn">Needs Human Review: ${ep.needs_human_review}</span>
        </div>
      </div>
      <div class="two-col small-text">
        <div>
          <strong>Sum Insured:</strong> ${money(p.sum_insured)}<br/>
          <strong>Room Rent Daily Cap:</strong> ${p.room_daily_cap ? money(p.room_daily_cap) : "No cap detected"} (Actual: ${money(p.actual_room_rate)}/day)<br/>
          <strong>Proportionate Excess Ratio:</strong> ${(p.room_excess_ratio * 100).toFixed(2)}%<br/>
          <strong>Exempt from Proportionate Deduction:</strong> ${(p.proportionate_exempt_categories || []).join(", ") || "None extracted"}
        </div>
        <div>
          <strong>Policy Deductible:</strong> ${money(p.deductible_amount)}<br/>
          <strong>Co-payment:</strong> ${p.copay_percent}% — ${esc(p.copay_note)}<br/>
          <strong>Active Disease Sub-limit:</strong> ${p.active_sublimit ? `${esc(p.active_sublimit.condition)} capped at ${money(p.active_sublimit.amount)}` : "None binding"}
        </div>
      </div>
      ${cov.waiting_periods.length ? `
        <hr style="border:none;border-top:1px solid var(--border);margin:14px 0;"/>
        <h4>Waiting Period Checks</h4>
        ${cov.waiting_periods.map((w) => `
          <div class="timeline-item">
            <strong>${esc(w.type.replace(/_/g, " "))}</strong> ${statusBadge(w.status)} ${statusBadge(w.epistemic_status)}
            <div class="small-text">${esc(w.explanation)}</div>
            ${w.clause_reference?.verbatim_excerpt ? `<div class="quote-box">${esc(w.clause_reference.clause_code)} (Pg ${w.clause_reference.page_number}): "${esc(w.clause_reference.verbatim_excerpt)}"</div>` : ""}
          </div>
        `).join("")}
      ` : ""}
    </div>

    <div class="card">
      <h3>Line-by-Line Expense Coverage &amp; Clause Traceability</h3>
      <div class="table-wrap"><table>
        <thead><tr><th>#</th><th>Hospital Bill Line Item</th><th class="num">Billed</th><th>Coverage</th><th>Certainty</th><th>Rationale &amp; Cited Policy Clauses</th></tr></thead>
        <tbody>
          ${cov.item_analyses.map((it) => `
            <tr>
              <td>${it.line_number}</td>
              <td><strong>${esc(it.description)}</strong><br/><span class="small-text">${esc(it.category)} · Bill Pg ${it.source_bill_page}</span></td>
              <td class="num">${money(it.billed_amount)}</td>
              <td>${statusBadge(it.coverage_status)}</td>
              <td>${statusBadge(it.epistemic_status)}</td>
              <td>
                <div>${esc(it.rationale)}</div>
                ${(it.notes || []).map((n) => `<div class="small-text" style="color:var(--info);">ℹ️ ${esc(n)}</div>`).join("")}
                ${(it.policy_clauses || []).filter((c) => c && c.clause_code).map((c) => `
                  <div class="quote-box"><strong>${esc(c.clause_code)} (${esc(c.title)}, Pg ${c.page_number}):</strong> "${esc(c.verbatim_excerpt)}"</div>
                `).join("")}
              </td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>
    </div>
  `;
}

function renderEstimationTab() {
  const est = state.currentClaimDetail.estimation;
  if (!est) return `<div class="card"><p class="muted">Upload a Policy PDF and Hospital Bill to run the deterministic financial estimator.</p></div>`;
  return `
    <div class="callout callout-info">
      <strong>Deterministic Calculation Engine (Python Decimal):</strong> Zero LLM arithmetic. Reproducibility SHA-256 Hash: <code>${esc(est.reproducibility_hash)}</code>
    </div>
    <div class="card">
      <h3>Step-by-Step Claim Settlement Waterfall</h3>
      <div class="table-wrap"><table>
        <thead><tr><th>Step</th><th>Calculation Component</th><th>Formula &amp; Breakdown</th><th class="num">Adjustment</th><th class="num">Running Payable</th></tr></thead>
        <tbody>
          ${est.calculation_steps.map((s) => `
            <tr style="${s.type === "FINAL_INSURER" ? "background:#f0fdf4;font-weight:700;" : ""}">
              <td>${s.step}</td>
              <td><strong>${esc(s.label)}</strong></td>
              <td>
                ${esc(s.formula)}
                ${(s.details || []).length ? `<ul style="margin:6px 0 0;padding-left:16px;font-size:0.82rem;color:var(--muted);">
                  ${s.details.map((det) => `<li>${esc(det.item)}: ${esc(det.formula || det.reason)} (${money(det.deduction || det.amount)})</li>`).join("")}
                </ul>` : ""}
              </td>
              <td class="num" style="color:${s.amount < 0 ? "var(--danger)" : "inherit"};">${money(s.amount)}</td>
              <td class="num"><strong>${money(s.running_payable)}</strong></td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>
    </div>
  `;
}

function renderVerificationTab() {
  const ver = state.currentClaimDetail.settlement_verification;
  if (!ver) {
    return `
      <div class="card">
        <h3>Settlement Verification Not Yet Run</h3>
        <p class="muted">Upload an Insurer Settlement Statement or Deduction Letter in Tab 1, or click below if already uploaded.</p>
        <button class="btn btn-primary" onclick="runSettlementVerification()">Verify Uploaded Settlement</button>
      </div>
    `;
  }
  return `
    <div class="callout ${ver.contestable_amount > 0 ? "callout-danger" : "callout-success"}">
      <strong>Verification Summary:</strong> ${esc(ver.summary_text)}
    </div>
    <div class="callout callout-info small-text">
      <strong>Neutrality Notice:</strong> Discrepancies identify deductions that warrant clarification, supporting documentation, or formal reassessment based strictly on uploaded documents. They do not automatically imply insurer wrongdoing.
    </div>
    <div class="card">
      <div class="card-header">
        <h3>Insurer Deduction Audit (${ver.discrepancies.length} Deductions Evaluated)</h3>
        ${ver.contestable_amount > 0 ? `<button class="btn btn-teal" onclick="generateGrievance()">Generate Evidence-Backed Grievance Draft →</button>` : ""}
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>Deducted Item</th><th class="num">Deducted</th><th>Insurer Stated Reason</th><th>Assessment</th><th>Grounded Analysis &amp; Policy Reference</th></tr></thead>
        <tbody>
          ${ver.discrepancies.map((d) => `
            <tr>
              <td><strong>${esc(d.item_description)}</strong><br/><span class="small-text">${esc(d.category)} · Letter Pg ${d.source_page}</span></td>
              <td class="num" style="color:var(--danger);font-weight:700;">${money(d.deducted_amount)}</td>
              <td>${esc(d.stated_reason)}</td>
              <td>${statusBadge(d.assessment)}</td>
              <td>
                <div>${esc(d.explanation)}</div>
                <div class="small-text" style="margin-top:4px;"><strong>Recommended Action:</strong> ${esc(d.recommended_action)}</div>
                ${d.matched_policy_clause ? `<div class="quote-box"><strong>${esc(d.matched_policy_clause.clause_code)} (Pg ${d.matched_policy_clause.page_number}):</strong> "${esc(d.matched_policy_clause.verbatim_excerpt)}"</div>` : ""}
              </td>
            </tr>
          `).join("")}
        </tbody>
      </table></div>
    </div>
  `;
}

function renderGrievanceTab() {
  const list = state.currentClaimDetail.grievances || [];
  if (!list.length) {
    return `
      <div class="card">
        <h3>Grievance &amp; Reconsideration Letter Builder</h3>
        <p class="muted">Generate a neutral, evidence-backed reassessment letter citing your exact policy clauses, hospital bill amounts, and IRDAI escalation workflow.</p>
        <button class="btn btn-teal" onclick="generateGrievance()">Generate Grievance Draft Now</button>
      </div>
    `;
  }
  const g = list[0];
  return `
    <div class="two-col">
      <div class="card">
        <div class="card-header">
          <h3>Editable Grievance Draft (v${g.version}) ${statusBadge(g.status)}</h3>
          <button class="btn btn-outline btn-sm" onclick="generateGrievance()">↻ Regenerate Fresh Draft</button>
        </div>
        <form onsubmit="saveGrievance(event, '${esc(g.id)}')">
          <label>Recipient
            <input id="grv-recipient" value="${esc(g.recipient)}" required />
          </label>
          <label>Subject
            <input id="grv-subject" value="${esc(g.subject)}" required />
          </label>
          <label>Status
            <select id="grv-status">
              ${["DRAFT", "READY_TO_SUBMIT", "SUBMITTED", "RESOLVED"].map((st) => `<option value="${st}" ${g.status === st ? "selected" : ""}>${st.replace(/_/g, " ")}</option>`).join("")}
            </select>
          </label>
          <label>Letter Body (Review &amp; customize before sending)
            <textarea id="grv-body" class="grievance-editor">${esc(g.letter_body)}</textarea>
          </label>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button type="submit" class="btn btn-primary">Save Draft</button>
            <button type="button" class="btn btn-outline" onclick="copyGrievanceText()">📋 Copy Letter</button>
            <button type="button" class="btn btn-outline" onclick="downloadGrievanceTxt()">⬇️ Download .TXT</button>
          </div>
        </form>
      </div>

      <div>
        <div class="card">
          <h3>Required Supporting Evidence Checklist</h3>
          ${(g.evidence_checklist || []).map((ev) => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:7px 0;border-bottom:1px solid var(--border);gap:10px;">
              <span>${esc(ev.item)}</span>
              ${ev.available ? `<span class="badge badge-success">Uploaded</span>` : `<span class="badge badge-warn">Attach Before Sending</span>`}
            </div>
          `).join("")}
        </div>

        <div class="card">
          <h3>IRDAI Escalation &amp; Next-Steps Guide</h3>
          ${(g.next_steps || []).map((s) => `
            <div class="timeline-item">
              <strong>Step ${s.step}: ${esc(s.stage)}</strong> <span class="badge badge-info">${esc(s.timeline)}</span>
              <div class="small-text" style="margin-top:4px;">${esc(s.action)}</div>
            </div>
          `).join("")}
        </div>
      </div>
    </div>
  `;
}

function renderTimelineTab() {
  const d = state.currentClaimDetail;
  const isReviewer = state.user.role === "reviewer";
  return `
    <div class="two-col">
      <div>
        <div class="card">
          <h3>Log Insurer Correspondence / Follow-up</h3>
          <form onsubmit="handleLogComm(event)">
            <label>Title
              <input id="comm-title" required placeholder="e.g., Submitted GRO grievance via portal (Token #GRV-9912)" />
            </label>
            <label>Details
              <textarea id="comm-details" rows="3" required placeholder="Summary of call, email, or insurer response..."></textarea>
            </label>
            <button type="submit" class="btn btn-primary btn-sm">Add to Claim Timeline</button>
          </form>
        </div>

        ${isReviewer ? `
          <div class="card" style="border-color:var(--teal);">
            <h3>🛡️ Claims Reviewer Formal Decision Panel</h3>
            <p class="small-text">Record a documented audit decision with supporting rationale (persisted to audit trail).</p>
            <form onsubmit="handleReviewerDecision(event)">
              <label>Audit Decision
                <select id="rev-decision" required>
                  <option value="REASSESSMENT_RECOMMENDED">Reassessment Recommended</option>
                  <option value="ESCALATED_TO_GRO">Escalated to Insurer GRO</option>
                  <option value="UPHELD_INSURER_DECISION">Upheld Insurer Decision</option>
                  <option value="PARTIALLY_APPROVED">Partially Approved</option>
                  <option value="APPROVED">Approved</option>
                  <option value="NEEDS_INFO">Needs Additional Information</option>
                </select>
              </label>
              <label>Recommended Admissible Payout (${state.currency})
                <input id="rev-payout" type="number" step="0.01" value="${d.claim.estimated_insurer_payout || ""}" />
              </label>
              <label>Evidence-Backed Rationale (min 10 chars)
                <textarea id="rev-rationale" rows="4" required placeholder="Cite verified policy clauses, bill line items, and settlement gaps..."></textarea>
              </label>
              <button type="submit" class="btn btn-teal">Record Reviewer Decision</button>
            </form>
          </div>
        ` : ""}
      </div>

      <div>
        ${d.reviewer_decisions.length ? `
          <div class="card">
            <h3>Recorded Reviewer Decisions (${d.reviewer_decisions.length})</h3>
            ${d.reviewer_decisions.map((dec) => `
              <div class="timeline-item" style="border-left-color:var(--teal);">
                <strong>${esc(dec.decision.replace(/_/g, " "))}</strong>
                <div class="small-text">By ${esc(dec.reviewer_name)} · ${esc(dec.created_at)} · Recommended Payout: ${money(dec.recommended_payout)}</div>
                <p style="margin:6px 0 0;font-size:0.9rem;">${esc(dec.rationale)}</p>
              </div>
            `).join("")}
          </div>
        ` : ""}

        <div class="card">
          <h3>Claim Chronological Timeline (${d.timeline.length} Events)</h3>
          ${d.timeline.map((ev) => `
            <div class="timeline-item">
              <div style="display:flex;justify-content:space-between;gap:8px;">
                <strong>${esc(ev.title)}</strong>
                <span class="small-text">${esc(ev.created_at.replace("T", " ").slice(0, 19))}</span>
              </div>
              <div class="small-text">${esc(ev.details)}</div>
            </div>
          `).join("")}
        </div>
      </div>
    </div>
  `;
}

async function handleDocUpload(ev) {
  ev.preventDefault();
  const docType = document.getElementById("upload-doc-type").value;
  const fileInput = document.getElementById("upload-file");
  if (!fileInput.files.length) return;
  const fd = new FormData();
  fd.append("doc_type", docType);
  fd.append("file", fileInput.files[0]);
  try {
    toast("Extracting document & running coverage rules…");
    const res = await api(`/api/claims/${state.currentClaimId}/documents`, { method: "POST", body: fd });
    state.currentClaimDetail = res.claim_detail;
    renderClaimDetailHeader();
    switchDetailTab("documents");
    toast(`Extracted '${fileInput.files[0].name}' (${res.extraction.page_count} page(s))`, "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function reRunAnalysis() {
  try {
    await api(`/api/claims/${state.currentClaimId}/analyze`, { method: "POST" });
    await openClaim(state.currentClaimId);
    toast("Coverage analysis & deterministic estimate refreshed.", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function runSettlementVerification() {
  try {
    await api(`/api/claims/${state.currentClaimId}/verify-settlement`, { method: "POST" });
    await openClaim(state.currentClaimId);
    switchDetailTab("verification");
    toast("Settlement verified against policy clauses.", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function generateGrievance() {
  try {
    await api(`/api/claims/${state.currentClaimId}/grievances`, { method: "POST" });
    await openClaim(state.currentClaimId);
    switchDetailTab("grievance");
    toast("Evidence-backed grievance draft generated!", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function saveGrievance(ev, grvId) {
  ev.preventDefault();
  try {
    await api(`/api/claims/${state.currentClaimId}/grievances/${grvId}`, {
      method: "PUT",
      json: {
        recipient: document.getElementById("grv-recipient").value,
        subject: document.getElementById("grv-subject").value,
        status: document.getElementById("grv-status").value,
        letter_body: document.getElementById("grv-body").value,
      },
    });
    await openClaim(state.currentClaimId);
    switchDetailTab("grievance");
    toast("Grievance draft saved.", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

function copyGrievanceText() {
  const txt = document.getElementById("grv-body")?.value || "";
  navigator.clipboard?.writeText(txt).then(() => toast("Letter copied to clipboard!", "success"));
}

function downloadGrievanceTxt() {
  const txt = document.getElementById("grv-body")?.value || "";
  const blob = new Blob([txt], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${state.currentClaimDetail.claim.claim_number}_grievance_letter.txt`;
  a.click();
}

async function handleLogComm(ev) {
  ev.preventDefault();
  try {
    await api(`/api/claims/${state.currentClaimId}/communications`, {
      method: "POST",
      json: {
        title: document.getElementById("comm-title").value,
        details: document.getElementById("comm-details").value,
      },
    });
    await openClaim(state.currentClaimId);
    switchDetailTab("timeline");
    toast("Communication logged to claim timeline.", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function handleReviewerDecision(ev) {
  ev.preventDefault();
  try {
    const payoutRaw = document.getElementById("rev-payout").value;
    const res = await api(`/api/claims/${state.currentClaimId}/reviewer-decision`, {
      method: "POST",
      json: {
        decision: document.getElementById("rev-decision").value,
        recommended_payout: payoutRaw ? Number(payoutRaw) : null,
        rationale: document.getElementById("rev-rationale").value,
        checked_evidence: (state.currentClaimDetail.documents || []).map((d) => d.filename),
      },
    });
    state.currentClaimDetail = res;
    renderClaimDetailHeader();
    switchDetailTab("timeline");
    toast("Reviewer decision recorded & audited.", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function loadAuditLogs() {
  try {
    const res = await api("/api/audit-logs");
    const wrap = document.getElementById("audit-table-wrap");
    wrap.innerHTML = `
      <table>
        <thead><tr><th>Timestamp (UTC)</th><th>Action</th><th>Actor Role</th><th>Resource</th><th>Redacted Details</th></tr></thead>
        <tbody>
          ${(res.audit_logs || []).map((l) => `
            <tr>
              <td class="small-text">${esc(l.created_at)}</td>
              <td><strong>${esc(l.action)}</strong></td>
              <td>${statusBadge(l.actor_role || "system")}</td>
              <td class="small-text">${esc(l.resource_type)}:${esc(l.resource_id || "")}</td>
              <td class="small-text">${esc(l.details_redacted)}</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;
  } catch (e) {
    toast(e.message, "error");
  }
}

async function loadSamplePdfs() {
  try {
    const res = await api("/api/sample-pdfs");
    document.getElementById("sample-pdfs-grid").innerHTML = (res.files || []).map((f) => `
      <div class="sample-item">
        <div><strong>${esc(f)}</strong><br/><span class="small-text">Realistic test PDF</span></div>
        <a class="btn btn-outline btn-sm" href="/api/sample-pdfs/${encodeURIComponent(f)}" target="_blank">Download PDF</a>
      </div>
    `).join("");
  } catch (e) {
    toast(e.message, "error");
  }
}

(async function boot() {
  await initAuthScreen();
  if (state.token && state.user) {
    try {
      await api("/api/auth/me");
      enterApp();
    } catch {
      logout();
    }
  }
})();
