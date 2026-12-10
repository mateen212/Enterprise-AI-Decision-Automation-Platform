(() => {
  let token = null;
  let profile = null;
  let selectedRequestId = null;
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
  const roles = () => new Set(profile?.roles || []);
  const hasRole = (...values) => values.some(value => roles().has(value));

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: { ...(options.headers || {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    });
    if (response.status === 401) throw new Error("Session expired. Sign in again.");
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
    return body;
  }
  const json = (value) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });
  const date = (value) => value ? new Date(value).toLocaleString() : "—";

  async function loadRequests() {
    const query = new URLSearchParams({ limit: "50" });
    if ($("request-search").value.trim()) query.set("q", $("request-search").value.trim());
    if ($("request-status").value) query.set("status_value", $("request-status").value);
    const result = await api(`/api/v1/dashboard/requests?${query}`);
    $("requests").innerHTML = result.items.length ? `<table><thead><tr><th>Request</th><th>Title</th><th>Amount</th><th>Status</th><th>Created</th></tr></thead><tbody>${result.items.map(row => `<tr><td><button class="secondary" data-request="${esc(row.id)}">${esc(row.id.slice(0,8))}</button></td><td>${esc(row.title)}</td><td>${esc(row.amount)} ${esc(row.currency)}</td><td class="status">${esc(row.status)}</td><td>${esc(date(row.created_at))}</td></tr>`).join("")}</tbody></table>` : "No visible requests";
    document.querySelectorAll("[data-request]").forEach(button => button.addEventListener("click", () => loadRequestDetail(button.dataset.request)));
  }

  async function loadRequestDetail(requestId) {
    selectedRequestId = requestId;
    try {
      const detail = await api(`/api/v1/dashboard/requests/${encodeURIComponent(requestId)}`);
      const sections = ["workflows", "predictions", "analyses", "decisions", "approvals", "automation"];
      const view = (name) => {
        const rows = detail[name] || [];
        return `<h3>${esc(name[0].toUpperCase() + name.slice(1))}</h3>${rows.length ? `<ul>${rows.map(row => `<li>${Object.entries(row).map(([key,value]) => `<b>${esc(key)}:</b> ${esc(typeof value === "object" ? JSON.stringify(value) : value)}`).join(" · ")}</li>`).join("")}</ul>` : `<p class="muted">No ${esc(name)} recorded</p>`}`;
      };
      $("request-detail").innerHTML = `<h3>${esc(detail.request.title || detail.request.id)}</h3><p>${esc(detail.request.status)} · ${esc(detail.request.amount)} ${esc(detail.request.currency)} · ${esc(detail.request.vendor)}</p>${sections.map(view).join("")}`;
      const canAudit = hasRole("admin", "auditor");
      $("audit-card").style.display = canAudit ? "block" : "none";
      if (canAudit) {
        try {
          const timeline = await api(`/api/v1/audit/requests/${encodeURIComponent(requestId)}/timeline`);
          $("audit-timeline").innerHTML = timeline.items.length ? `<ol>${timeline.items.map(item => `<li><b>${esc(item.event_type)}</b> · ${esc(date(item.timestamp || item.created_at))} · ${esc(item.outcome || "")}</li>`).join("")}</ol>` : "No audit events";
        } catch (error) { $("audit-timeline").textContent = error.message; }
      }
      if (hasRole("admin", "model_reviewer") && ["approved", "rejected", "completed"].includes(detail.request.status)) {
        $("request-detail").innerHTML += `<form id="feedback-form"><label for="feedback-label">Verified outcome label</label><select id="feedback-label"><option value="low">Low risk</option><option value="elevated">Elevated risk</option></select><button type="submit">Record verified label</button></form>`;
        $("feedback-form").addEventListener("submit", async event => {
          event.preventDefault();
          try { await api(`/api/v1/ml/feedback/requests/${encodeURIComponent(requestId)}`, json({ label: $("feedback-label").value })); $("request-detail").insertAdjacentHTML("beforeend", "<p>Verified label recorded.</p>"); }
          catch (error) { $("error").textContent = error.message; }
        });
      }
    } catch (error) { $("request-detail").textContent = error.message; }
  }

  async function loadModels() {
    const models = await api("/api/v1/ml/purchase-risk/models");
    const datasets = hasRole("admin", "model_reviewer", "model_approver") ? await api("/api/v1/ml/datasets") : [];
    $("models").innerHTML = models.length ? models.map(model => {
      const canReview = hasRole("admin", "model_approver") && model.status === "candidate" && model.promotion_status === "pending";
      const canActivate = hasRole("admin") && model.promotion_status === "approved" && model.status !== "active";
      const activateText = model.status === "retired" ? "Roll back to this model" : "Activate approved model";
      const actions = `${canReview ? `<button data-review="${esc(model.id)}" data-decision="approved">Approve candidate</button><button class="danger" data-review="${esc(model.id)}" data-decision="rejected">Reject candidate</button>` : ""}${canActivate ? `<button data-activate="${esc(model.id)}">${activateText}</button>` : ""}${hasRole("admin", "model_reviewer") && model.status === "active" ? `<button class="secondary" data-drift="${esc(model.id)}">Check prediction drift</button>` : ""}`;
      return `<div><b>${esc(model.model_name)}</b><br><span class="badge">${esc(model.version)} · ${esc(model.status)}</span><br><span class="muted">Holdout accuracy: ${esc(model.metrics?.controlled_evaluation?.test?.accuracy ?? model.metrics?.holdout_accuracy ?? "not evaluated")}</span><br>${actions}</div>`;
    }).join("<hr>") : "No models registered";
    $("dataset-status").textContent = datasets.length ? `${datasets.length} immutable dataset snapshot(s); latest ${datasets[0].row_count} rows, hash ${datasets[0].snapshot_hash.slice(0,12)}…` : "No dataset snapshots";
    if (datasets.length && hasRole("admin", "model_reviewer")) $("dataset-status").innerHTML += ` <button class="secondary" data-train="${esc(datasets[0].id)}">Train candidate from latest snapshot</button>`;
    document.querySelectorAll("[data-review]").forEach(button => button.addEventListener("click", async () => {
      try { await api(`/api/v1/ml/models/${button.dataset.review}/promotion-review`, json({ decision: button.dataset.decision })); await loadModels(); }
      catch (error) { $("error").textContent = error.message; }
    }));
    document.querySelectorAll("[data-activate]").forEach(button => button.addEventListener("click", async () => {
      try { await api(`/api/v1/ml/purchase-risk/models/${button.dataset.activate}/activate`, json({})); await loadModels(); }
      catch (error) { $("error").textContent = error.message; }
    }));
    document.querySelectorAll("[data-drift]").forEach(button => button.addEventListener("click", async () => {
      try { const result = await api(`/api/v1/ml/models/${button.dataset.drift}/drift-check`, json({})); alert(`Prediction distribution PSI ${Number(result.psi).toFixed(4)} · ${result.recommendation}`); }
      catch (error) { $("error").textContent = error.message; }
    }));
    document.querySelectorAll("[data-train]").forEach(button => button.addEventListener("click", async () => {
      try { await api(`/api/v1/ml/datasets/${button.dataset.train}/train`, json({})); await loadModels(); }
      catch (error) { $("error").textContent = error.message; }
    }));
  }

  async function load() {
    $("error").textContent = "";
    const tasks = await Promise.allSettled([
      api("/api/v1/dashboard/summary"), loadRequests(), api("/api/v1/approvals?status_value=pending"), loadModels(),
    ]);
    if (tasks[0].status === "fulfilled") $("summary").innerHTML = Object.entries(tasks[0].value).map(([key,value]) => `<div>${esc(key)} <b>${esc(value)}</b></div>`).join("") || "No requests yet";
    else $("summary").textContent = tasks[0].reason.message;
    if (tasks[2].status === "fulfilled") {
      const canApprove = hasRole("admin", "approver");
      const approvals = tasks[2].value;
      $("approvals").innerHTML = approvals.length ? `<table><thead><tr><th>Request</th><th>Approval</th><th>Due</th><th>Action</th></tr></thead><tbody>${approvals.map(row => `<tr><td><button class="secondary" data-request="${esc(row.request_id)}">${esc(row.request_id.slice(0,8))}</button></td><td>${esc(row.status)}</td><td>${esc(date(row.due_date))}</td><td>${canApprove ? `<button data-approval="${esc(row.id)}" data-outcome="approved">Approve</button><button class="danger" data-approval="${esc(row.id)}" data-outcome="rejected">Reject</button>` : "Read only"}</td></tr>`).join("")}</tbody></table>` : "No pending approvals";
      document.querySelectorAll("[data-approval]").forEach(button => button.addEventListener("click", async () => {
        try { await api(`/api/v1/approvals/${button.dataset.approval}/resolve`, json({ outcome: button.dataset.outcome })); await load(); }
        catch (error) { $("error").textContent = error.message; }
      }));
      document.querySelectorAll("[data-request]").forEach(button => button.addEventListener("click", () => loadRequestDetail(button.dataset.request)));
    } else $("approvals").textContent = tasks[2].reason.message;
    if (tasks[1].status === "rejected") $("requests").textContent = tasks[1].reason.message;
    if (tasks[3].status === "rejected") $("models").textContent = tasks[3].reason.message;
  }

  $("login-form").addEventListener("submit", async event => {
    event.preventDefault(); $("error").textContent = "";
    try {
      const result = await fetch("/api/v1/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tenant_id: $("tenant").value, email: $("email").value, password: $("password").value }) });
      const body = await result.json();
      if (!result.ok) throw new Error(body.detail || "Sign in failed");
      token = body.access_token;
      profile = await api("/api/v1/auth/me");
      $("login").style.display = "none"; $("app").style.display = "block";
      $("identity").textContent = profile.email;
      $("profile").innerHTML = `<div>${esc(profile.email)}</div><div class="muted">Roles: ${esc(profile.roles.join(", ") || "user")}</div>`;
      $("audit-card").style.display = hasRole("admin", "auditor") ? "block" : "none";
      $("create-dataset").style.display = hasRole("admin", "model_reviewer") ? "inline-block" : "none";
      $("approvals").parentElement.style.display = hasRole("admin", "approver") ? "block" : "none";
      await load();
    } catch (error) { token = null; $("error").textContent = error.message; }
  });
  $("refresh").addEventListener("click", () => load().catch(error => $("error").textContent = error.message));
  $("search-requests").addEventListener("click", () => loadRequests().catch(error => $("requests").textContent = error.message));
  $("request-search").addEventListener("keydown", event => { if (event.key === "Enter") loadRequests().catch(error => $("requests").textContent = error.message); });
  $("create-dataset").addEventListener("click", async () => {
    try { const data = await api("/api/v1/ml/datasets", json({})); $("dataset-status").textContent = `Snapshot ${data.row_count} verified rows · ${data.snapshot_hash}`; await loadModels(); }
    catch (error) { $("dataset-status").textContent = error.message; }
  });
  $("logout").addEventListener("click", () => { token = null; profile = null; selectedRequestId = null; $("app").style.display = "none"; $("login").style.display = "block"; $("identity").textContent = ""; });
})();
