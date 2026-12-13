(() => {
  let token = null;
  let profile = null;
  let selectedRequestId = null;
  let tenantUsers = [];
  let csvPreviewKey = null;
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
  const roles = () => new Set(profile?.roles || []);
  const hasRole = (...values) => values.some(value => roles().has(value));
  const errorMessage = (detail) => {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map(issue => {
      const location = Array.isArray(issue?.loc) ? issue.loc.filter(part => part !== "body").join(".") : "";
      const message = typeof issue?.msg === "string" ? issue.msg : "Invalid input";
      return location ? `${location}: ${message}` : message;
    }).join("; ");
    return "";
  };

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: { ...(options.headers || {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    });
    if (response.status === 401) throw new Error("Session expired. Sign in again.");
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorMessage(body.detail) || `Request failed (${response.status})`);
    return body;
  }

  async function downloadApiFile(path, filename) {
    const response = await fetch(path, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      cache: "no-store",
    });
    if (response.status === 401) throw new Error("Session expired. Sign in again.");
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(errorMessage(body.detail) || `Download failed (${response.status})`);
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.hidden = true;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const json = (value) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });
  const date = (value) => value ? new Date(value).toLocaleString() : "—";
  const showNotice = (message, type = "error") => {
    const notice = $("error");
    notice.textContent = message;
    notice.className = `notice global-error ${type}`;
  };

  function createWorkflowField(field) {
    const id = `workflow-action-${field.name}`;
    if (field.type === "checkbox") {
      const label = document.createElement("label");
      label.className = "dialog-checkbox";
      const input = document.createElement("input");
      input.id = id;
      input.name = field.name;
      input.type = "checkbox";
      input.required = Boolean(field.required);
      const text = document.createElement("span");
      text.textContent = field.label;
      label.append(input, text);
      return label;
    }

    const wrapper = document.createElement("div");
    const label = document.createElement("label");
    label.htmlFor = id;
    label.textContent = field.label;
    let control;
    if (field.type === "textarea") {
      control = document.createElement("textarea");
      control.rows = field.rows || 4;
    } else if (field.type === "select") {
      control = document.createElement("select");
      for (const option of field.options || []) {
        const element = document.createElement("option");
        element.value = option.value;
        element.textContent = option.label;
        control.append(element);
      }
    } else {
      control = document.createElement("input");
      control.type = field.type || "text";
    }
    control.id = id;
    control.name = field.name;
    control.required = Boolean(field.required);
    if (field.maxLength) control.maxLength = field.maxLength;
    if (field.minLength) control.minLength = field.minLength;
    if (field.placeholder) control.placeholder = field.placeholder;
    if (field.value !== undefined) control.value = field.value;
    wrapper.append(label, control);
    if (field.hint) {
      const hint = document.createElement("p");
      hint.className = "field-hint";
      hint.textContent = field.hint;
      wrapper.append(hint);
    }
    return wrapper;
  }

  function runWorkflowDialog(config, action) {
    const dialog = $("workflow-action-dialog");
    const form = $("workflow-action-form");
    const fields = $("workflow-action-fields");
    const error = $("workflow-action-error");
    const submit = $("workflow-action-submit");
    const cancel = $("workflow-action-cancel");
    $("workflow-action-title").textContent = config.title;
    $("workflow-action-description").textContent = config.description;
    fields.replaceChildren(...config.fields.map(createWorkflowField));
    error.textContent = "";
    error.hidden = true;
    submit.textContent = config.submitLabel || "Submit";
    submit.classList.toggle("danger", Boolean(config.danger));
    submit.disabled = false;
    cancel.disabled = false;
    return new Promise(resolve => {
      let settled = false;
      let busy = false;
      const cleanup = () => {
        form.removeEventListener("submit", onSubmit);
        cancel.removeEventListener("click", onCancel);
        dialog.removeEventListener("cancel", onDialogCancel);
        dialog.removeEventListener("close", onDialogClose);
      };
      const finish = value => {
        if (settled) return;
        settled = true;
        cleanup();
        if (dialog.open) dialog.close();
        resolve(value);
      };
      const onCancel = () => { if (!busy) dialog.close(); };
      const onDialogCancel = event => { if (busy) event.preventDefault(); };
      const onDialogClose = () => finish(null);
      const onSubmit = async event => {
        event.preventDefault();
        const controls = [...fields.querySelectorAll("input, textarea, select")];
        controls.forEach(control => {
          const isCheckbox = control.type === "checkbox";
          control.setCustomValidity(control.required && (isCheckbox ? !control.checked : !control.value.trim())
            ? (isCheckbox ? "Confirm this action to continue." : "Enter a non-blank value.")
            : "");
        });
        if (!form.reportValidity()) return;
        const values = Object.fromEntries(new FormData(form).entries());
        controls.forEach(control => {
          if (control.type === "checkbox") values[control.name] = control.checked;
          else values[control.name] = control.value.trim();
        });
        busy = true;
        submit.disabled = true;
        cancel.disabled = true;
        submit.textContent = "Submitting…";
        error.textContent = "";
        error.hidden = true;
        try {
          finish(await action(values));
        } catch (failure) {
          busy = false;
          submit.disabled = false;
          cancel.disabled = false;
          submit.textContent = config.submitLabel || "Submit";
          error.textContent = failure.message || "The action failed. Review the fields and try again.";
          error.hidden = false;
        }
      };
      form.addEventListener("submit", onSubmit);
      cancel.addEventListener("click", onCancel);
      dialog.addEventListener("cancel", onDialogCancel);
      dialog.addEventListener("close", onDialogClose);
      dialog.showModal();
      fields.querySelector("input:not([type=checkbox]), textarea, select")?.focus();
    });
  }

  async function loadRequests() {
    const query = new URLSearchParams({ limit: "50" });
    if ($("request-search").value.trim()) query.set("q", $("request-search").value.trim());
    if ($("request-status").value) query.set("status_value", $("request-status").value);
    const result = await api(`/api/v1/dashboard/requests?${query}`);
    const requestActions = row => {
      if (row.request_type === "purchase_request") return `<div class="button-row"><button data-start-workflow="${esc(row.id)}">Run workflow</button>${hasRole("decision_evaluator") ? `<button data-evaluate="${esc(row.id)}">Evaluate</button>` : ""}${hasRole("admin") && row.status === "approved" ? `<button data-automation="${esc(row.id)}">Create mock PO</button>` : ""}</div>`;
      if (row.request_type === "customer_complaint") return `<div class="button-row">${hasRole("admin", "decision_evaluator") && row.status === "submitted" ? `<button data-complaint-process="${esc(row.id)}">Triage</button>` : ""}${hasRole("admin", "approver") && row.status === "in_review" ? `<button data-complaint-review="${esc(row.id)}">Review</button><button class="secondary" data-complaint-resolve="${esc(row.id)}">Resolve</button>` : ""}</div>`;
      if (row.request_type === "financial_transaction") return `<div class="button-row">${hasRole("admin", "decision_evaluator") && row.status === "submitted" ? `<button data-financial-process="${esc(row.id)}">Evaluate</button>` : ""}${hasRole("admin", "approver") && row.status === "in_review" && row.submitted_by !== profile?.id ? `<button data-financial-review="${esc(row.id)}">Review</button>` : ""}${hasRole("admin", "approver") && row.status === "approved" && row.submitted_by !== profile?.id ? `<button class="secondary" data-financial-execute="${esc(row.id)}">Execute mock transaction</button>` : ""}</div>`;
      if (["employee_request", "vendor_invoice", "operational_issue"].includes(row.request_type)) return `<div class="button-row">${hasRole("admin", "decision_evaluator") && row.status === "submitted" ? `<button data-domain-process="${esc(row.id)}" data-type="${esc(row.request_type)}">Evaluate</button>` : ""}${hasRole("admin", "approver") && row.status === "in_review" && row.submitted_by !== profile?.id ? `<button data-domain-review="${esc(row.id)}" data-type="${esc(row.request_type)}">Review</button>` : ""}${row.request_type === "vendor_invoice" && row.status === "in_review" && row.submitted_by === profile?.id ? `<button class="secondary" data-invoice-information="${esc(row.id)}">Add requested PO reference</button>` : ""}${hasRole("admin", "approver") && row.status === "approved" && row.submitted_by !== profile?.id ? `<button class="secondary" data-domain-execute="${esc(row.id)}" data-type="${esc(row.request_type)}">Execute mock action</button>` : ""}</div>`;
      return `<span class="muted">Intake only</span>`;
    };
    $("requests").innerHTML = result.items.length ? `<table><thead><tr><th>Request</th><th>Category</th><th>Title</th><th>Amount</th><th>Status</th><th>Created</th><th>Workflow</th></tr></thead><tbody>${result.items.map(row => `<tr><td><button class="secondary" data-request="${esc(row.id)}">${esc(row.id.slice(0,8))}</button></td><td>${esc(row.request_type.replaceAll("_", " "))}</td><td>${esc(row.title)}</td><td>${row.amount == null ? "—" : `${esc(row.amount)} ${esc(row.currency || "")}`}</td><td><span class="status ${esc(row.status)}">${esc(row.status.replaceAll("_", " "))}${row.escalation_status === "escalated" ? " · escalated" : ""}</span></td><td>${esc(date(row.created_at))}</td><td>${requestActions(row)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty-state"><strong>No visible requests yet</strong>Submit a request to begin.</div>`;
    const analysisSelect = $("analysis-request");
    if (analysisSelect) analysisSelect.innerHTML = `<option value="">Select a request</option>${result.items.map(row => `<option value="${esc(row.id)}">${esc(row.title)} · ${esc(row.id.slice(0,8))}</option>`).join("")}`;
    document.querySelectorAll("[data-request]").forEach(button => button.addEventListener("click", () => loadRequestDetail(button.dataset.request)));
    document.querySelectorAll("[data-complaint-process]").forEach(button => button.onclick = async () => {
      const requestId = button.dataset.complaintProcess;
      try {
        const result = await api(`/api/v1/complaints/${encodeURIComponent(requestId)}/process`, json({}));
        await load();
        await loadRequestDetail(requestId);
        const knowledge = result.knowledge_status === "unavailable"
          ? ` Knowledge retrieval unavailable: ${result.knowledge_error || "embedding model unavailable"}.`
          : result.knowledge_status === "retrieved" ? " Tenant knowledge evidence was retrieved." : " No tenant knowledge evidence was available.";
        showNotice(`Complaint triaged. Status: ${result.status}. Policy outcome: ${result.decision}.${knowledge}`, result.knowledge_status === "unavailable" ? "warning" : "success");
      } catch (error) { showNotice(`Complaint triage failed: ${error.message}`); }
    });
    document.querySelectorAll("[data-financial-process]").forEach(button => button.onclick = async () => {
      const requestId = button.dataset.financialProcess;
      try {
        const result = await api(`/api/v1/financial-transactions/${encodeURIComponent(requestId)}/process`, json({}));
        await load(); await loadRequestDetail(requestId);
        showNotice(`Transaction evaluated. Status: ${result.status}. Risk: ${result.risk_level}. Policy: ${result.policy_evaluation.policy_version}. Human approval is required.`, result.status === "rejected" ? "warning" : "success");
      } catch (error) { showNotice(`Transaction evaluation failed: ${error.message}`); }
    });
    document.querySelectorAll("[data-financial-review]").forEach(button => button.onclick = async () => {
      const id = button.dataset.financialReview;
      const result = await runWorkflowDialog({
        title: "Review financial transaction",
        description: "Record an independent approval decision. This review does not send a payment.",
        submitLabel: "Save review",
        fields: [
          { name: "outcome", label: "Decision", type: "select", required: true, options: [{ value: "approve", label: "Approve" }, { value: "reject", label: "Reject" }] },
          { name: "comment", label: "Review comment", type: "textarea", required: true, minLength: 1, maxLength: 1000 },
        ],
      }, values => api(`/api/v1/financial-transactions/${encodeURIComponent(id)}/review`, json({ outcome: values.outcome, comment: values.comment })));
      if (result === null) return;
      await load(); await loadRequestDetail(id);
      showNotice(`Transaction review recorded: ${result.outcome || "complete"}.`, "success");
    });
    document.querySelectorAll("[data-financial-execute]").forEach(button => button.onclick = async () => {
      const id = button.dataset.financialExecute;
      const result = await runWorkflowDialog({
        title: "Execute mock transaction",
        description: "This records a mock transaction only. No payment will be sent.",
        submitLabel: "Record mock action",
        fields: [{ name: "acknowledge_mock", label: "I understand this action is mock-only and has no external payment effect.", type: "checkbox", required: true }],
      }, () => api(`/api/v1/financial-transactions/${encodeURIComponent(id)}/execute-mock`, { method: "POST" }));
      if (result === null) return;
      await load(); await loadRequestDetail(id);
      showNotice(`Mock transaction ${result.action_status}. No external payment was sent.`, "success");
    });
    document.querySelectorAll("[data-domain-process]").forEach(button => button.onclick = async () => {
      const type = button.dataset.type; const id = button.dataset.domainProcess;
      try { const result = await api(`/api/v1/domain-workflows/${type}/${encodeURIComponent(id)}/process`, json({})); await load(); await loadRequestDetail(id); showNotice(`${type.replaceAll("_", " ")} evaluated: ${result.outcome}; status ${result.status}. ${result.explanation}`, result.status === "rejected" ? "warning" : "success"); }
      catch (error) { showNotice(`Evaluation failed: ${error.message}`); }
    });
    document.querySelectorAll("[data-domain-review]").forEach(button => button.onclick = async () => {
      const id = button.dataset.domainReview;
      const result = await runWorkflowDialog({
        title: `Review ${button.dataset.type.replaceAll("_", " ")}`,
        description: "Choose the permitted review outcome and leave a short explanation.",
        submitLabel: "Save review",
        fields: [
          { name: "outcome", label: "Decision", type: "select", required: true, options: [{ value: "approve", label: "Approve" }, { value: "reject", label: "Reject" }, { value: "request_information", label: "Request more information" }] },
          { name: "comment", label: "Review comment", type: "textarea", required: true, minLength: 1, maxLength: 1000 },
        ],
      }, values => api(`/api/v1/domain-workflows/${button.dataset.type}/${encodeURIComponent(id)}/review`, json({ outcome: values.outcome, comment: values.comment })));
      if (result === null) return;
      await load(); await loadRequestDetail(id);
      showNotice(`Review recorded: ${result.outcome || "complete"}.`, "success");
    });
    document.querySelectorAll("[data-domain-execute]").forEach(button => button.onclick = async () => {
      const id = button.dataset.domainExecute;
      const result = await runWorkflowDialog({
        title: "Execute mock action",
        description: "This records a mock result only. It does not contact HR, accounting, or incident systems.",
        submitLabel: "Record mock action",
        fields: [{ name: "acknowledge_mock", label: "I understand this action does not contact an external system.", type: "checkbox", required: true }],
      }, () => api(`/api/v1/domain-workflows/${button.dataset.type}/${encodeURIComponent(id)}/execute-mock`, { method: "POST" }));
      if (result === null) return;
      await load(); await loadRequestDetail(id);
      showNotice(`Mock action ${result.status}. No external system was contacted.`, "success");
    });
    document.querySelectorAll("[data-invoice-information]").forEach(button => button.onclick = async () => {
      const id = button.dataset.invoiceInformation;
      const result = await runWorkflowDialog({
        title: "Add invoice purchase-order reference",
        description: "Enter the reference requested by the reviewer. Adding it does not independently verify the purchase order.",
        submitLabel: "Submit reference",
        fields: [{ name: "purchase_order", label: "Purchase-order reference", type: "text", required: true, maxLength: 300 }],
      }, values => api(`/api/v1/domain-workflows/vendor_invoice/${encodeURIComponent(id)}/information`, json({ purchase_order: values.purchase_order })));
      if (result === null) return;
      await load(); await loadRequestDetail(id);
      showNotice("Information recorded. The invoice returned to submitted for reevaluation.", "success");
    });
    document.querySelectorAll("[data-complaint-review]").forEach(button => button.onclick = async () => {
      const id = button.dataset.complaintReview;
      const result = await runWorkflowDialog({
        title: "Review customer complaint",
        description: "Select an outcome allowed by the evaluated policy and explain the review.",
        submitLabel: "Save review",
        fields: [
          { name: "outcome", label: "Decision", type: "select", required: true, options: [{ value: "approve", label: "Approve for permitted resolution" }, { value: "reject", label: "Reject" }, { value: "request_information", label: "Request more information" }] },
          { name: "comment", label: "Review comment", type: "textarea", required: true, minLength: 1, maxLength: 1000 },
        ],
      }, values => api(`/api/v1/complaints/${encodeURIComponent(id)}/review`, json({ outcome: values.outcome, comment: values.comment })));
      if (result === null) return;
      await load(); await loadRequestDetail(id);
      showNotice(`Complaint review recorded: ${result.outcome || "complete"}.`, "success");
    });
    document.querySelectorAll("[data-complaint-resolve]").forEach(button => button.onclick = async () => {
      const id = button.dataset.complaintResolve;
      const result = await runWorkflowDialog({
        title: "Resolve or escalate complaint",
        description: "The available actions are limited by the active policy evaluation. Record a clear response or escalation note.",
        submitLabel: "Submit outcome",
        fields: [
          { name: "action", label: "Action", type: "select", required: true, options: [{ value: "close_with_response", label: "Close with response" }, { value: "escalate", label: "Escalate for priority review" }] },
          { name: "comment", label: "Resolution note", type: "textarea", required: true, minLength: 1, maxLength: 1000 },
        ],
      }, values => api(`/api/v1/complaints/${encodeURIComponent(id)}/resolve`, json({ action: values.action, comment: values.comment })));
      if (result === null) return;
      await load(); await loadRequestDetail(id);
      showNotice(`Complaint outcome recorded: ${result.status || "complete"}.`, "success");
    });
    document.querySelectorAll("[data-start-workflow]").forEach(button => button.onclick = async () => {
      try { await api(`/api/v1/workflows/purchase-requests/${encodeURIComponent(button.dataset.startWorkflow)}`, json({})); await load(); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-evaluate]").forEach(button => button.onclick = async () => {
      try { await api(`/api/v1/decisions/purchase/${encodeURIComponent(button.dataset.evaluate)}`, { method: "POST" }); await load(); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-automation]").forEach(button => button.onclick = async () => {
      const id = button.dataset.automation;
      const result = await runWorkflowDialog({
        title: "Create mock purchase order",
        description: "This records the mock purchase-order action only. No ERP or purchasing system will be contacted.",
        submitLabel: "Record mock PO",
        fields: [{ name: "acknowledge_mock", label: "I understand that no external purchase order will be created.", type: "checkbox", required: true }],
      }, async () => {
        const detail = await api(`/api/v1/dashboard/requests/${encodeURIComponent(id)}`);
        const decision = detail.decisions.find(item => item.authorization_status === "authoritative") || detail.decisions[0];
        const workflow = detail.workflows[0];
        if (!decision || !workflow) throw new Error("Authorized decision and workflow evidence are required before execution.");
        return api(`/api/v1/automation/purchase-orders/${encodeURIComponent(id)}`, json({ decision_id: decision.id, workflow_run_id: workflow.id }));
      });
      if (result === null) return;
      await load(); await loadRequestDetail(id);
      showNotice("Mock purchase order recorded. No external order was created.", "success");
    });
  }

  async function loadWorkflows() {
    const runs = await api("/api/v1/workflows?limit=100");
    $("workflow-list").innerHTML = runs.length ? `<table><thead><tr><th>Workflow</th><th>Request</th><th>Status</th><th>Current step</th><th>Started</th><th>Failure</th></tr></thead><tbody>${runs.map(run => `<tr><td><button class="secondary" data-workflow="${esc(run.id)}">${esc(String(run.id).slice(0,8))}</button></td><td>${esc(String(run.request_id).slice(0,8))}</td><td><span class="status ${esc(run.status)}">${esc(run.status.replaceAll("_", " "))}</span></td><td>${esc(run.current_step || "—")}</td><td>${esc(date(run.started_at))}</td><td>${esc(run.failure_reason || "—")}</td></tr>`).join("")}</tbody></table>` : `<div class="empty-state"><strong>No workflow runs</strong>Submit a purchase request to start a workflow.</div>`;
    document.querySelectorAll("[data-workflow]").forEach(button => button.addEventListener("click", () => loadWorkflowDetail(button.dataset.workflow)));
  }

  async function loadWorkflowDetail(id) {
    const detail = $("workflow-detail");
    detail.textContent = "Loading workflow events and tasks…";
    try {
      const [run, events, tasks] = await Promise.all([
        api(`/api/v1/workflows/${encodeURIComponent(id)}`),
        api(`/api/v1/workflows/${encodeURIComponent(id)}/events`),
        api(`/api/v1/workflows/${encodeURIComponent(id)}/tasks`),
      ]);
      const eventRows = events.map(item => `<li><b>${esc(item.event_type)}</b> · ${esc(item.step || "workflow")} · ${esc(date(item.created_at))} · ${esc(item.from_state || "—")} → ${esc(item.to_state || "—")}</li>`).join("");
      const taskRows = tasks.map(item => `<div class="evidence-card"><b>${esc(item.task_type)}</b> · <span class="status ${esc(item.status)}">${esc(item.status)}</span><p>${esc(item.failure_reason || (item.output ? JSON.stringify(item.output) : "No task output"))}</p></div>`).join("");
      detail.innerHTML = `<h3>Run ${esc(String(run.id))}</h3><p>${esc(run.status)} · ${esc(run.current_step || "No current step")} · ${esc(run.failure_reason || "No failure reason")}</p><h3>Workflow events</h3>${eventRows ? `<ol>${eventRows}</ol>` : "No events"}<h3>Step tasks</h3><div class="list-stack">${taskRows || "No tasks"}</div>`;
    } catch (error) { detail.textContent = error.message; }
  }

  async function loadImportHistory() {
    const jobs = await api("/api/v1/imports");
    $("imports-list").innerHTML = jobs.length ? `<table><thead><tr><th>Import</th><th>Source</th><th>Status</th><th>Rows</th><th>Created</th><th>Report</th></tr></thead><tbody>${jobs.map(job => `<tr><td>${esc(String(job.id).slice(0,8))}</td><td>${esc(job.source_name || job.source_type)}</td><td><span class="status ${esc(job.status)}">${esc(job.status.replaceAll("_", " "))}</span></td><td>${esc(job.inserted_rows)} imported · ${esc(job.duplicate_rows ?? job.skipped_rows)} duplicates · ${esc(job.rejected_rows)} rejected</td><td>${esc(date(job.started_at))}</td><td><button class="secondary" data-import-errors="${esc(job.id)}">View errors</button></td></tr>`).join("")}</tbody></table>` : `<div class="empty-state"><strong>No imports yet</strong>Preview a CSV before importing it.</div>`;
    document.querySelectorAll("[data-import-errors]").forEach(button => button.addEventListener("click", async () => {
      try {
        const [job, report] = await Promise.all([
          api(`/api/v1/imports/${encodeURIComponent(button.dataset.importErrors)}`),
          api(`/api/v1/imports/${encodeURIComponent(button.dataset.importErrors)}/errors`),
        ]);
        $("csv-preview-result").innerHTML = `<div class="evidence-card"><b>Import report · ${esc(job.status)}</b><p>${esc(JSON.stringify(job.error_summary || {}))}</p><p>${report.errors.length ? esc(report.errors.map(row => `Row ${row.row_number} · ${row.field_name}: ${row.explanation}`).join("\n")) : "No row-level errors."}</p></div>`;
      } catch (error) { $("csv-preview-result").textContent = error.message; }
    }));
  }

  function csvCurrentKey() {
    const file = $("csv-file").files[0];
    if (!file) return "";
    return JSON.stringify([file.name, file.size, file.lastModified, $("csv-request-type").value, $("csv-mapping").value]);
  }

  async function searchKnowledge(event) {
    event?.preventDefault();
    const status = $("rag-status");
    status.textContent = "Searching this tenant's indexed documents…";
    $("rag-results").replaceChildren();
    try {
      const results = await api("/api/v1/knowledge/search", json({ query: $("rag-query").value, limit: Number($("rag-limit").value) }));
      status.textContent = results.length ? `${results.length} passage(s) returned by tenant-scoped semantic search.` : "No indexed passages matched this question.";
      $("rag-results").innerHTML = results.map(result => `<article class="evidence-card"><b>${esc(result.title)} · ${esc(result.version)}</b><div class="list-row-meta">Chunk ${esc(result.chunk_index)} · similarity ${esc(Number(result.similarity).toFixed(4))} · document ${esc(String(result.document_id))}</div><p>${esc(result.content)}</p></article>`).join("");
    } catch (error) { status.textContent = `Search unavailable: ${error.message}`; }
  }

  async function checkLlmProvider() {
    const target = $("llm-provider-status");
    target.textContent = "Checking the configured local Ollama provider…";
    target.className = "notice";
    try {
      const status = await api("/api/v1/analysis/status");
      target.className = `notice ${status.available ? "success" : "error"}`;
      target.textContent = `${status.provider} · ${status.model} · ${status.available ? (status.model_available ? "Available with configured model" : "Provider available; configured model missing") : `Unavailable: ${status.reason}`}`;
    } catch (error) { target.className = "notice error"; target.textContent = `Provider status unavailable: ${error.message}`; }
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
      const complaintHistory = detail.request.request_type === "customer_complaint"
        ? `<h3>Complaint processing and resolution history</h3>${(detail.events || []).length ? `<ol>${detail.events.map(event => { const evaluation = event.data?.policy_evaluation; return `<li><b>${esc(event.event_type.replaceAll("_", " "))}</b> · ${esc(date(event.created_at))}${event.data?.priority ? `<p>Priority: ${esc(event.data.priority)} · Classification: ${esc(event.data.classification)} · Knowledge: ${esc(event.data.knowledge_status)}${event.data.knowledge_error ? ` · ${esc(event.data.knowledge_error)}` : ""}</p>` : ""}${evaluation ? `<p>Policy ${esc(evaluation.policy_version)} · Outcome: ${esc(evaluation.outcome)} · Rule: ${esc(evaluation.matched_rule_id || "default")} · Reviewer role: ${esc((evaluation.required_reviewer_roles || []).join(", ") || "none")} · Resolution allowed: ${esc((evaluation.allowed_resolution_actions || []).join(", ") || "none")}</p><p>${esc(evaluation.explanation || "")}${evaluation.missing_evidence?.length ? ` Missing evidence: ${esc(evaluation.missing_evidence.join(", "))}.` : ""}</p>` : event.data?.explanation ? `<p>${esc(event.data.explanation)}</p>` : ""}${event.data?.comment ? `<p>${esc(event.data.comment)}</p>` : ""}${event.data?.action ? `<p>Action: ${esc(event.data.action)}${event.data?.escalation_status ? ` · ${esc(event.data.escalation_status)}` : ""}</p>` : ""}</li>`; }).join("")}</ol>` : `<p class="muted">No complaint processing events</p>`}` : "";
      const financialHistory = detail.request.request_type === "financial_transaction"
        ? `<h3>Financial transaction history</h3>${(detail.events || []).length ? `<ol>${detail.events.map(event => `<li><b>${esc(event.event_type.replaceAll("_", " "))}</b> · ${esc(date(event.created_at))}${event.data?.risk_level ? `<p>Risk: ${esc(event.data.risk_level)} · Policy: ${esc(event.data.policy_evaluation?.policy_version || event.data.policy_version || "—")}</p>` : ""}${event.data?.policy_evaluation?.explanation ? `<p>${esc(event.data.policy_evaluation.explanation)}</p>` : ""}${event.data?.comment ? `<p>${esc(event.data.comment)}</p>` : ""}${event.data?.action ? `<p>${esc(event.data.action)} · ${esc(event.data.status || "")}</p>` : ""}</li>`).join("")}</ol>` : `<p class="muted">No transaction events recorded</p>`}` : "";
      const domainHistory = ["employee_request", "vendor_invoice", "operational_issue"].includes(detail.request.request_type)
        ? `<h3>Workflow history</h3>${(detail.events || []).length ? `<ol>${detail.events.filter(event => event.event_type.startsWith(`${detail.request.request_type}_`)).map(event => `<li><b>${esc(event.event_type.replaceAll("_", " "))}</b> · ${esc(date(event.created_at))}<p>Status: ${esc(event.data?.status || event.new_state || "—")} · Policy: ${esc(event.data?.policy_version || "—")}${event.data?.classification ? ` · Classification: ${esc(event.data.classification)}` : ""}${event.data?.risk_level ? ` · Risk: ${esc(event.data.risk_level)}` : ""}${event.data?.severity ? ` · Severity: ${esc(event.data.severity)}` : ""}</p>${event.data?.explanation ? `<p>${esc(event.data.explanation)}</p>` : ""}${event.data?.comment ? `<p>${esc(event.data.comment)}</p>` : ""}${event.data?.outcome === "escalate" ? `<p class="badge warning">Escalated for priority human response</p>` : ""}</li>`).join("")}</ol>` : `<p class="muted">No workflow events recorded</p>`}` : "";
      const escalationText = detail.request.escalation_status === "escalated" ? " · Escalation: escalated" : "";
      $("request-detail").innerHTML = `<h3>${esc(detail.request.title || detail.request.id)}</h3><p>${esc(detail.request.status)}${esc(escalationText)} · ${esc(detail.request.amount)} ${esc(detail.request.currency)} ${esc(detail.request.vendor)}</p>${complaintHistory}${financialHistory}${domainHistory}${sections.map(view).join("")}`;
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

  async function loadAdmin() {
    const admin = hasRole("admin");
    for (const id of ["nav-users", "nav-policies", "nav-documents", "nav-integrations"]) $(id).hidden = !admin;
    if (!admin) { tenantUsers = []; return tenantUsers; }
    const [organization, users, invitations, policies, complaintPolicies, financialPolicies, employeePolicies, invoicePolicies, operationsPolicies, documents, integrations] = await Promise.all([
      api("/api/v1/admin/organization"), api("/api/v1/admin/users"), api("/api/v1/admin/users/invitations"),
      api("/api/v1/policies/purchase"), api("/api/v1/policies/complaints"), api("/api/v1/policies/financial-transactions"),
      api("/api/v1/policies/domain/employee_request"), api("/api/v1/policies/domain/vendor_invoice"), api("/api/v1/policies/domain/operational_issue"),
      api("/api/v1/knowledge/documents"), api("/api/v1/integrations"),
    ]);
    tenantUsers = users;
    $("organization-name").value = organization.name;
    $("organization-timezone").value = organization.timezone;
    $("organization-locale").value = organization.locale;
    $("tenant-name-display").textContent = organization.name;
    $("users-list").innerHTML = users.map(user => `<div class="list-row"><div class="list-row-main"><div class="list-row-title">${esc(user.email)} ${user.id === profile.id ? `<span class="badge info">You</span>` : ""}</div><div class="list-row-meta"><span class="status ${esc(user.status)}">${esc(user.status)}</span> · ${esc(user.roles.join(", ") || "employee")}</div></div><div class="inline-actions">${user.id !== profile.id ? `<select data-roles="${esc(user.id)}" aria-label="Roles for ${esc(user.email)}"><option value="employee">employee</option><option value="approver">approver</option><option value="decision_evaluator">decision_evaluator</option><option value="auditor">auditor</option><option value="admin">admin</option></select><button class="secondary" data-save-roles="${esc(user.id)}">Save role</button><button class="${user.status === "active" ? "danger" : "secondary"}" data-user-status="${esc(user.id)}" data-status="${user.status === "active" ? "suspended" : "active"}">${user.status === "active" ? "Suspend" : "Activate"}</button>` : ""}</div></div>`).join("") || `<div class="empty-state"><strong>No users found</strong>Invite a teammate to get started.</div>`;
    $("policies-list").innerHTML = policies.map(p => `<div class="list-row"><div class="list-row-main"><div class="list-row-title">${esc(p.version)}</div><div class="list-row-meta"><span class="status ${p.active ? "active" : "draft"}">${p.active ? "Active" : "Draft / inactive"}</span> · Effective ${esc(p.effective_at || "not scheduled")}</div></div><div class="inline-actions">${p.active ? `<button class="secondary" data-policy-action="deactivate" data-policy="${esc(p.id)}">Deactivate</button>` : `<button data-policy-action="activate" data-policy="${esc(p.id)}">Activate</button>`}</div></div>`).join("") || `<div class="empty-state"><strong>No purchase policies</strong>Create a structured policy draft before evaluating requests.</div>`;
    $("complaint-policies-list").innerHTML = complaintPolicies.map(p => `<div class="list-row"><div class="list-row-main"><div class="list-row-title">${esc(p.version)} · ${p.active ? "Active" : "Draft / inactive"}</div><div class="list-row-meta">${(p.rules.rules || []).length} executable rule(s) · Default: ${esc(p.rules.default_outcome)} · Review roles: ${esc((p.rules.default_required_reviewer_roles || []).join(", "))}</div></div><div class="inline-actions">${p.active ? `<button class="secondary" data-complaint-policy-action="deactivate" data-policy="${esc(p.id)}">Deactivate</button>` : `<button data-complaint-policy-action="activate" data-policy="${esc(p.id)}">Activate</button>`}</div></div>`).join("") || `<div class="empty-state"><strong>No complaint policies</strong>Save and activate a tenant policy to process complaints.</div>`;
    $("financial-policies-list").innerHTML = financialPolicies.map(p => `<div class="list-row"><div class="list-row-main"><div class="list-row-title">${esc(p.version)} · ${p.active ? "Active" : "Draft / inactive"}</div><div class="list-row-meta">Maximum: ${esc(p.rules.maximum_amount ?? "none")} · Restricted currencies: ${esc((p.rules.restricted_currencies || []).join(", ") || "none")} · Review roles: ${esc((p.rules.required_reviewer_roles || []).join(", "))}</div></div>${p.active ? `<span class="badge success">Active</span>` : `<button data-financial-policy-activate="${esc(p.id)}">Activate</button>`}</div>`).join("") || `<div class="empty-state"><strong>No financial policies</strong>Save and activate a tenant policy before evaluating transactions.</div>`;
    const renderDomainPolicies = (items, element, type) => { $(element).innerHTML = items.map(p => `<div class="list-row"><div class="list-row-main"><div class="list-row-title">${esc(p.version)} · ${p.active ? "Active" : "Draft / inactive"}</div><div class="list-row-meta">${esc(JSON.stringify(p.rules))}</div></div>${p.active ? `<span class="badge success">Active</span>` : `<button data-domain-policy-activate="${esc(p.id)}" data-type="${type}">Activate</button>`}</div>`).join("") || `<div class="empty-state"><strong>No ${type.replaceAll("_", " ")} policies</strong>Save and activate a tenant policy first.</div>`; };
    renderDomainPolicies(employeePolicies, "employee-policies-list", "employee_request");
    renderDomainPolicies(invoicePolicies, "invoice-policies-list", "vendor_invoice");
    renderDomainPolicies(operationsPolicies, "operations-policies-list", "operational_issue");
    $("documents-list").innerHTML = documents.map(d => `<div class="list-row"><div class="list-row-main"><div class="list-row-title">${esc(d.title)}</div><div class="list-row-meta">Version ${esc(d.version)} · <span class="status ${esc(d.status)}">${esc(d.status)}</span></div></div><div class="inline-actions">${d.status === "indexed" ? `<button class="secondary" data-document-download="${esc(d.id)}">Download</button>` : ""}<button class="danger" data-document-delete="${esc(d.id)}">Delete</button></div></div>`).join("") || `<div class="empty-state"><strong>No knowledge documents</strong>Upload a TXT or text PDF document to begin processing.</div>`;
    $("integrations-list").innerHTML = integrations.map(i => `<div class="list-row"><div class="list-row-main"><div class="list-row-title">${esc(i.name)}</div><div class="list-row-meta"><span class="status ${esc(i.status)}">${esc(i.status)}</span> · PostgreSQL configuration</div></div><div class="inline-actions"><button class="secondary" data-integration-test="${esc(i.id)}">Test</button><button class="secondary" data-integration-preview="${esc(i.id)}">Preview</button></div></div>`).join("") || `<div class="empty-state"><strong>No integration configurations</strong>Credentials are resolved server-side by secret reference.</div>`;
    document.querySelectorAll("[data-save-roles]").forEach(button => button.onclick = async () => {
      const select = document.querySelector(`[data-roles="${CSS.escape(button.dataset.saveRoles)}"]`);
      try { await api(`/api/v1/admin/users/${encodeURIComponent(button.dataset.saveRoles)}/roles`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ roles: [select.value] }) }); await loadAdmin(); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-user-status]").forEach(button => button.onclick = async () => {
      try { await api(`/api/v1/admin/users/${encodeURIComponent(button.dataset.userStatus)}/status`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: button.dataset.status }) }); await loadAdmin(); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-policy-action]").forEach(button => button.onclick = async () => {
      try { await api(`/api/v1/policies/purchase/${button.dataset.policy}/${button.dataset.policyAction}`, button.dataset.policyAction === "activate" ? json({}) : { method: "POST" }); await loadAdmin(); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-complaint-policy-action]").forEach(button => button.onclick = async () => {
      try { await api(`/api/v1/policies/complaints/${encodeURIComponent(button.dataset.policy)}/${button.dataset.complaintPolicyAction}`, { method: "POST" }); await loadAdmin(); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-financial-policy-activate]").forEach(button => button.onclick = async () => {
      try { await api(`/api/v1/policies/financial-transactions/${encodeURIComponent(button.dataset.financialPolicyActivate)}/activate`, { method: "POST" }); await loadAdmin(); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-domain-policy-activate]").forEach(button => button.onclick = async () => {
      try { await api(`/api/v1/policies/domain/${button.dataset.type}/${encodeURIComponent(button.dataset.domainPolicyActivate)}/activate`, { method: "POST" }); await loadAdmin(); }
      catch (error) { showNotice(`Policy activation failed: ${error.message}`); }
    });
    document.querySelectorAll("[data-document-delete]").forEach(button => button.onclick = async () => {
      if (!confirm("Delete this document and its indexed chunks?")) return;
      try { await api(`/api/v1/knowledge/documents/${button.dataset.documentDelete}`, { method: "DELETE" }); await loadAdmin(); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-document-download]").forEach(button => button.onclick = async () => {
      const id = button.dataset.documentDownload;
      button.disabled = true;
      try {
        await downloadApiFile(`/api/v1/knowledge/documents/${encodeURIComponent(id)}/content`, `knowledge-${id}.bin`);
        showNotice("Document download started.", "success");
      } catch (error) {
        showNotice(`Document download failed: ${error.message}`);
      } finally {
        button.disabled = false;
      }
    });
    document.querySelectorAll("[data-integration-test]").forEach(button => button.onclick = async () => {
      try { const result = await api(`/api/v1/integrations/${button.dataset.integrationTest}/test`, { method: "POST" }); alert(`Connection test: ${JSON.stringify(result).slice(0, 500)}`); }
      catch (error) { $("error").textContent = error.message; }
    });
    document.querySelectorAll("[data-integration-preview]").forEach(button => button.onclick = async () => {
      const requestType = prompt("Request type (for example purchase_request)");
      if (!requestType) return;
      const mappingText = prompt('JSON column mapping (example {"title":"title","description":"description","amount":"amount"})');
      if (!mappingText) return;
      try { const result = await api(`/api/v1/integrations/${button.dataset.integrationPreview}/preview`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ request_type: requestType, mapping: JSON.parse(mappingText) }) }); alert(JSON.stringify(result).slice(0, 2000)); }
      catch (error) { $("error").textContent = error.message; }
    });
    return tenantUsers;
  }

  async function load() {
    $("error").textContent = "";
    $("error").className = "notice error global-error";
    const tasks = await Promise.allSettled([
      api("/api/v1/dashboard/summary"), loadRequests(),
      api("/api/v1/approvals").then(rows => rows.filter(row => ["pending", "assigned"].includes(row.status))),
      loadModels(), loadAdmin(),
    ]);
    if (tasks[0].status === "fulfilled") $("summary").innerHTML = Object.entries(tasks[0].value).map(([key,value]) => `<div>${esc(key.replaceAll("_", " "))}<b>${esc(value)}</b></div>`).join("") || "No requests yet";
    else $("summary").textContent = tasks[0].reason.message;
    if (tasks[2].status === "fulfilled") {
      const approvals = tasks[2].value;
      const requiredRoles = row => Array.isArray(row.required_roles) ? row.required_roles : [];
      const mayResolve = row => row.request_owner_id !== profile.id
        && (!row.assigned_to || row.assigned_to === profile.id)
        && requiredRoles(row).some(role => hasRole(role));
      const assignmentControl = row => {
        if (!hasRole("admin") || row.assigned_to) return "";
        const eligible = tenantUsers.filter(user => user.status === "active"
          && user.id !== row.request_owner_id
          && user.roles.some(role => requiredRoles(row).includes(role)));
        if (!eligible.length) return "No eligible active approver";
        return `<label for="approval-assignee-${esc(row.id)}">Assign to</label><select id="approval-assignee-${esc(row.id)}" data-approval-assignee="${esc(row.id)}">${eligible.map(user => `<option value="${esc(user.id)}">${esc(user.email)} · ${esc(user.roles.join(", "))}</option>`).join("")}</select><button class="secondary" data-assign-approval="${esc(row.id)}">Assign</button>`;
      };
      const resolveControl = row => mayResolve(row)
        ? `<button data-approval="${esc(row.id)}" data-outcome="approved">Approve</button><button class="danger" data-approval="${esc(row.id)}" data-outcome="rejected">Reject</button>`
        : row.assigned_to && row.assigned_to !== profile.id ? "Assigned to another approver" : "Read only";
      $("approvals").innerHTML = approvals.length ? `<div class="table-scroll"><table><thead><tr><th>Request</th><th>Approval</th><th>Due</th><th>Assignment and action</th></tr></thead><tbody>${approvals.map(row => `<tr><td><button class="secondary" data-request="${esc(row.request_id)}">${esc(row.request_id.slice(0,8))}</button></td><td>${esc(row.status)}</td><td>${esc(date(row.due_date))}</td><td>${assignmentControl(row)}${resolveControl(row)}</td></tr>`).join("")}</tbody></table></div>` : "No pending approvals";
      document.querySelectorAll("[data-approval]").forEach(button => button.addEventListener("click", async () => {
        const outcome = button.dataset.outcome;
        const result = await runWorkflowDialog({
          title: outcome === "approved" ? "Approve request" : "Reject request",
          description: "Record your human approval decision and comment. An approved action still has its own authorization check.",
          submitLabel: outcome === "approved" ? "Record approval" : "Record rejection",
          danger: outcome === "rejected",
          fields: [{ name: "comments", label: "Decision comment", type: "textarea", required: true, minLength: 1, maxLength: 2000 }],
        }, values => api(`/api/v1/approvals/${encodeURIComponent(button.dataset.approval)}/resolve`, json({ outcome, comments: values.comments })));
        if (result === null) return;
        await load();
        showNotice(`Approval ${outcome} recorded.`, "success");
      }));
      document.querySelectorAll("[data-assign-approval]").forEach(button => button.addEventListener("click", async () => {
        const select = document.querySelector(`[data-approval-assignee="${CSS.escape(button.dataset.assignApproval)}"]`);
        if (!select?.value) return;
        try { await api(`/api/v1/approvals/${encodeURIComponent(button.dataset.assignApproval)}/assign`, json({ assigned_to: select.value })); await load(); }
        catch (error) { $("error").textContent = error.message; }
      }));
      document.querySelectorAll("[data-request]").forEach(button => button.addEventListener("click", () => loadRequestDetail(button.dataset.request)));
    } else $("approvals").textContent = tasks[2].reason.message;
    if (tasks[1].status === "rejected") $("requests").textContent = tasks[1].reason.message;
    if (tasks[3].status === "rejected") $("models").textContent = tasks[3].reason.message;
    if (hasRole("admin")) {
      $("nav-imports").hidden = false;
      loadImportHistory().catch(error => { $("imports-list").textContent = error.message; });
    }
  }

  $("login-form").addEventListener("submit", async event => {
    event.preventDefault(); $("error").textContent = "";
    try {
      const result = await fetch("/api/v1/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tenant_id: $("tenant").value, email: $("email").value, password: $("password").value }) });
      const body = await result.json();
      if (!result.ok) throw new Error(errorMessage(body.detail) || "Sign in failed");
      token = body.access_token;
      profile = await api("/api/v1/auth/me");
      $("login").style.display = "none"; $("app").style.display = "block";
      $("identity").textContent = profile.email;
      $("identity-avatar").textContent = (profile.email || "U").slice(0, 1).toUpperCase();
      $("profile").innerHTML = `<div>${esc(profile.email)}</div><div class="muted">Roles: ${esc(profile.roles.join(", ") || "user")}</div>`;
      $("audit-card").style.display = hasRole("admin", "auditor") ? "block" : "none";
      $("nav-audit").hidden = !hasRole("admin", "auditor");
      $("nav-models").hidden = !hasRole("admin", "decision_evaluator", "model_reviewer", "model_approver");
      $("model-bootstrap").hidden = !hasRole("admin");
      $("nav-approvals").hidden = !hasRole("admin", "approver");
      $("create-dataset").style.display = hasRole("admin", "model_reviewer") ? "inline-block" : "none";
      $("approvals").parentElement.style.display = hasRole("admin", "approver") ? "block" : "none";
      window.selectWorkspaceView?.("overview");
      await load();
      window.selectWorkspaceView?.("overview");
    } catch (error) { token = null; $("error").textContent = error.message; }
  });
  $("invitation-form").addEventListener("submit", async event => {
    event.preventDefault();
    const status = $("invitation-status");
    status.textContent = "Accepting the one-time invitation…";
    try {
      const result = await api("/api/v1/admin/users/invitations/accept", json({
        token: $("invitation-token").value,
        password: $("invitation-password").value,
      }));
      $("tenant").value = result.tenant_id;
      $("email").value = result.email;
      $("invitation-token").value = "";
      $("invitation-password").value = "";
      status.textContent = `Invitation accepted for ${result.email}. Sign in with the password you just set.`;
    } catch (error) { status.textContent = error.message; }
  });
  $("refresh").addEventListener("click", () => load().catch(error => $("error").textContent = error.message));
  $("change-password-form").addEventListener("submit", async event => {
    event.preventDefault();
    const status = $("password-change-status");
    status.textContent = "";
    try {
      await api("/api/v1/auth/change-password", json({
        current_password: $("current-password").value,
        new_password: $("new-password").value,
      }));
      event.target.reset();
      status.textContent = "Password updated. Sign out of other open tabs and sign in again with the new password.";
    } catch (error) {
      status.textContent = error.message;
    }
  });
  $("search-requests").addEventListener("click", () => loadRequests().catch(error => $("requests").textContent = error.message));
  $("request-search").addEventListener("keydown", event => { if (event.key === "Enter") loadRequests().catch(error => $("requests").textContent = error.message); });
  $("create-dataset").addEventListener("click", async () => {
    try { const data = await api("/api/v1/ml/datasets", json({})); $("dataset-status").textContent = `Snapshot ${data.row_count} verified rows · ${data.snapshot_hash}`; await loadModels(); }
    catch (error) { $("dataset-status").textContent = error.message; }
  });
  $("model-bootstrap-form").addEventListener("submit", async event => {
    event.preventDefault();
    const output = $("model-bootstrap-status");
    const file = $("model-bootstrap-file").files[0];
    if (!file) { output.textContent = "Choose the synthetic JSON dataset first."; return; }
    let data;
    try { data = JSON.parse(await file.text()); }
    catch { output.textContent = "The selected file is not valid JSON."; return; }
    if (!data || !Array.isArray(data.examples)) { output.textContent = "Dataset must contain an examples array."; return; }
    if (!confirm(`Train a local candidate from ${data.examples.length} explicitly synthetic examples? This creates a pending model review and does not activate it.`)) return;
    output.textContent = "Validating the synthetic dataset and training an initial candidate…";
    try {
      const result = await api("/api/v1/ml/purchase-risk/models/bootstrap", json({ examples: data.examples }));
      const accuracy = result.model.metrics?.controlled_evaluation?.test?.accuracy;
      output.textContent = `Candidate ${result.model.version} created from ${result.dataset.row_count} synthetic examples; snapshot ${result.dataset.snapshot_hash}. Independent review: ${result.promotion.status}. Test accuracy ${accuracy ?? "unavailable"} is synthetic-only and is not a real-world performance claim. Model remains inactive.`;
      event.target.reset();
      await loadModels();
    } catch (error) { output.textContent = `Candidate training failed: ${error.message}`; }
  });
  $("logout").addEventListener("click", () => { token = null; profile = null; selectedRequestId = null; $("app").style.display = "none"; $("login").style.display = "grid"; $("identity").textContent = ""; $("tenant-name-display").textContent = "Your workspace"; });
  const updateRequestForm = () => {
    const requestType = $("request-type").value;
    const isPurchase = requestType === "purchase_request";
    $("purchase-fields").hidden = !isPurchase;
    $("category-fields").hidden = isPurchase;
    $("request-category-details").required = !isPurchase;
    const needsMoney = ["financial_transaction", "vendor_invoice"].includes(requestType);
    $("category-amount-fields").hidden = !needsMoney;
    $("category-amount").required = needsMoney;
    $("category-currency").required = needsMoney;
    $("request-amount").required = isPurchase;
    $("request-currency").required = isPurchase;
    const examples = {
      customer_complaint: { customer_reference: "customer-123", product_or_service: "Example product", severity: "normal", customer_impact: 2, evidence: [] },
      financial_transaction: { transaction_reference: "txn-123", counterparty: "Example counterparty" },
      employee_request: { request_kind: "leave", start_date: "2026-12-20", end_date: "2026-12-21" },
      vendor_invoice: { vendor_id: "vendor-123", invoice_number: "INV-123", invoice_date: "2026-12-01" },
      operational_issue: { affected_service: "example-service", severity: "medium" },
    };
    if (!isPurchase) $("request-category-details").value = JSON.stringify(examples[requestType], null, 2);
    const hints = {
      customer_complaint: "Required: customer_reference and product_or_service. Optional: severity (normal/high/critical), customer_impact (0–5), and evidence labels declared by the submitter.",
      financial_transaction: "Required: transaction_reference, counterparty, positive amount, and three-letter currency. This records and flags transactions; it never releases payment.",
      employee_request: "Required: request_kind. Use leave with start_date/end_date, or system_access with requested_resource.",
      vendor_invoice: "Required: vendor_id, invoice_number, invoice_date, positive amount, and three-letter currency.",
      operational_issue: "Required: affected_service and severity (low, medium, high, critical).",
    };
    $("request-type-hint").textContent = isPurchase
      ? "Purchase requests can be sent through the current ML, knowledge, decision, approval, and mock-action stages."
      : hints[requestType];
  };
  $("request-type").addEventListener("change", updateRequestForm);
  updateRequestForm();
  $("request-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const requestType = $("request-type").value;
      const payload = { title: $("request-title").value, description: $("request-description").value };
      if (requestType === "purchase_request") {
        payload.amount = Number($("request-amount").value);
        payload.currency = $("request-currency").value;
        payload.vendor = $("request-vendor").value;
      } else {
        payload.category_details = JSON.parse($("request-category-details").value);
        if (["financial_transaction", "vendor_invoice"].includes(requestType)) {
          payload.amount = Number($("category-amount").value);
          payload.currency = $("category-currency").value;
        }
      }
      const created = await api("/api/v1/requests", json({ request_type: requestType, payload }));
      if (created.workflow_support === "purchase_request") {
        const workflow = await api(`/api/v1/workflows/purchase-requests/${encodeURIComponent(created.id)}`, json({}));
        $("request-create-status").textContent = `Request ${created.id} created; workflow ${workflow.status || workflow.id}. Use the evaluator's decision action to continue.`;
      } else if (created.workflow_support === "manual_complaint_triage") {
        $("request-create-status").textContent = `Complaint ${created.id} submitted. Status: submitted. An administrator or decision evaluator must select Triage in Requests; processing is a separate step.`;
      } else if (created.workflow_support === "manual_financial_review") {
        $("request-create-status").textContent = `Financial transaction ${created.id} submitted. Status: submitted. An administrator or decision evaluator must evaluate it; any permitted mock action requires an independent human approval.`;
      } else if (created.workflow_support === "manual_employee_review") {
        $("request-create-status").textContent = `Employee request ${created.id} submitted. Status: submitted. A decision evaluator must evaluate tenant policy, then an independent approver reviews it; any execution is mock-only.`;
      } else if (created.workflow_support === "manual_invoice_review") {
        $("request-create-status").textContent = `Vendor invoice ${created.id} submitted. Status: submitted. A decision evaluator must evaluate tenant policy, then an independent approver reviews it; any disposition is mock-only.`;
      } else if (created.workflow_support === "manual_incident_review") {
        $("request-create-status").textContent = `Operational issue ${created.id} submitted. Status: submitted. A decision evaluator must evaluate tenant policy, then an independent approver reviews it; any resolution is mock-only.`;
      } else {
        $("request-create-status").textContent = `Request ${created.id} created as ${requestType.replaceAll("_", " ")}. It is stored for intake; no workflow handoff is available for this category.`;
      }
      event.target.reset(); updateRequestForm(); await load();
    } catch (error) { $("request-create-status").textContent = error.message; }
  });
  $("invite-user-form").addEventListener("submit", async event => {
    event.preventDefault();
    try { const invite = await api("/api/v1/admin/users/invitations", json({ email: $("invite-email").value, role: $("invite-role").value })); $("user-invite-result").textContent = `One-time invite (deliver securely; email delivery is not configured): ${invite.invitation_token}`; await loadAdmin(); }
    catch (error) { $("user-invite-result").textContent = error.message; }
  });
  $("organization-form").addEventListener("submit", async event => {
    event.preventDefault();
    try { await api("/api/v1/admin/organization", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: $("organization-name").value, timezone: $("organization-timezone").value, locale: $("organization-locale").value }) }); await loadAdmin(); }
    catch (error) { $("error").textContent = error.message; }
  });
  const buildPolicyRules = () => ({
    auto_approve_limit: Number($("policy-auto-limit").value),
    human_review_above: Number($("policy-human-limit").value),
    require_human_review_for_elevated_risk: $("policy-elevated-risk").checked,
    reject_policy_conflicts: $("policy-reject-conflicts").checked,
    approval_due_hours: Number($("policy-due-hours").value),
    approval_roles: [...document.querySelectorAll('input[name="policy-approval-role"]:checked')].map(input => input.value),
  });
  const syncPolicyPreview = () => { $("policy-rules").value = JSON.stringify(buildPolicyRules(), null, 2); };
  for (const id of ["policy-auto-limit", "policy-human-limit", "policy-elevated-risk", "policy-reject-conflicts", "policy-due-hours"]) {
    $(id).addEventListener("input", syncPolicyPreview);
    $(id).addEventListener("change", syncPolicyPreview);
  }
  document.querySelectorAll('input[name="policy-approval-role"]').forEach(input => input.addEventListener("change", syncPolicyPreview));
  syncPolicyPreview();

  $("policy-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const rules = buildPolicyRules();
      if (!rules.approval_roles.length) throw new Error("Select at least one required approver role.");
      syncPolicyPreview();
      await api("/api/v1/policies/purchase", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ version: $("policy-version").value, rules, activate: false }) });
      await loadAdmin();
    } catch (error) { $("error").textContent = error instanceof SyntaxError ? "Policy rules must be valid JSON." : error.message; }
  });
  $("complaint-policy-rules").value = JSON.stringify({
    default_outcome: "require_human_review",
    default_required_reviewer_roles: ["approver"],
    default_allowed_resolution_actions: ["close_with_response", "escalate"],
    rules: [
      { id: "critical_safety_escalation", when: { priorities: ["critical"] }, outcome: "escalate", required_reviewer_roles: ["approver"], allowed_resolution_actions: ["escalate"], explanation: "Critical complaints must be escalated." },
      { id: "high_product_evidence", when: { categories: ["product_quality"], priorities: ["high"] }, outcome: "require_human_review", required_reviewer_roles: ["approver"], allowed_resolution_actions: ["close_with_response", "escalate"], required_evidence: ["receipt", "product_photo"], explanation: "High priority product complaints require proof before resolution." },
    ],
  }, null, 2);
  $("complaint-policy-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const rules = JSON.parse($("complaint-policy-rules").value);
      await api("/api/v1/policies/complaints", { ...json({ version: $("complaint-policy-version").value, rules }), method: "PUT" });
      await loadAdmin();
    } catch (error) { $("error").textContent = error instanceof SyntaxError ? "Complaint policy must be valid JSON." : error.message; }
  });
  $("financial-policy-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const rules = JSON.parse($("financial-policy-rules").value);
      await api("/api/v1/policies/financial-transactions", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ version: $("financial-policy-version").value, rules }),
      });
      await loadAdmin();
    } catch (error) { $("error").textContent = error instanceof SyntaxError ? "Financial policy must be valid JSON." : error.message; }
  });
  for (const [type, formId, versionId, rulesId] of [
    ["employee_request", "employee-policy-form", "employee-policy-version", "employee-policy-rules"],
    ["vendor_invoice", "invoice-policy-form", "invoice-policy-version", "invoice-policy-rules"],
    ["operational_issue", "operations-policy-form", "operations-policy-version", "operations-policy-rules"],
  ]) {
    $(formId).addEventListener("submit", async event => {
      event.preventDefault();
      try {
        const rules = JSON.parse($(rulesId).value);
        await api(`/api/v1/policies/domain/${type}`, json({ version: $(versionId).value, rules }));
        await loadAdmin();
      } catch (error) { showNotice(error instanceof SyntaxError ? "Policy rules must be valid JSON." : error.message); }
    });
  }
  $("document-form").addEventListener("submit", async event => {
    event.preventDefault(); const form = new FormData(); form.append("title", $("document-title").value); form.append("version", $("document-version").value); form.append("file", $("document-file").files[0]);
    try { await api("/api/v1/knowledge/documents", { method: "POST", body: form }); await loadAdmin(); }
    catch (error) { $("error").textContent = error.message; }
  });
  $("integration-form").addEventListener("submit", async event => {
    event.preventDefault();
    const config = { host: $("integration-host").value, port: Number($("integration-port").value), database: $("integration-database").value, username: $("integration-username").value, table: $("integration-table").value };
    try { await api("/api/v1/integrations", json({ name: $("integration-name").value, provider: "postgresql", secret_reference: $("integration-secret").value, config })); await loadAdmin(); }
    catch (error) { $("error").textContent = error.message; }
  });

  $("refresh-workflows").addEventListener("click", () => loadWorkflows().catch(error => { $("workflow-list").textContent = error.message; }));
  $("rag-form").addEventListener("submit", searchKnowledge);
  $("check-llm").addEventListener("click", checkLlmProvider);
  $("analysis-form").addEventListener("submit", async event => {
    event.preventDefault();
    const target = $("analysis-result");
    target.textContent = "Requesting structured analysis from the configured provider…";
    try {
      const result = await api(`/api/v1/analysis/purchase/${encodeURIComponent($("analysis-request").value)}`, { method: "POST" });
      target.innerHTML = `<article class="evidence-card"><b>${esc(result.provider)} · ${esc(result.model)}</b><p>${esc(JSON.stringify(result.analysis, null, 2))}</p><div class="list-row-meta">Created ${esc(date(result.created_at))} · request ${esc(String(result.request_id))}</div></article>`;
    } catch (error) { target.textContent = `Analysis unavailable: ${error.message}`; }
  });
  $("csv-file").addEventListener("change", () => { csvPreviewKey = null; $("csv-import").disabled = true; });
  for (const id of ["csv-request-type", "csv-mapping"]) $(id).addEventListener("input", () => { csvPreviewKey = null; $("csv-import").disabled = true; });
  $("csv-preview").addEventListener("click", async () => {
    const file = $("csv-file").files[0];
    const output = $("csv-preview-result");
    csvPreviewKey = null;
    $("csv-import").disabled = true;
    if (!file) { output.textContent = "Choose a CSV file first."; return; }
    let mapping;
    try { mapping = JSON.parse($("csv-mapping").value); if (!mapping || Array.isArray(mapping) || typeof mapping !== "object") throw new Error(); }
    catch { output.textContent = "Column mapping must be a JSON object."; return; }
    const form = new FormData(); form.append("file", file); form.append("request_type", $("csv-request-type").value); form.append("mapping", JSON.stringify(mapping));
    output.textContent = "Validating the CSV without importing rows…";
    try {
      const result = await api("/api/v1/imports/preview", { method: "POST", body: form });
      csvPreviewKey = csvCurrentKey();
      output.innerHTML = `<div class="evidence-card"><b>Preview · ${esc(result.total_rows)} rows · ${esc(result.valid_rows)} valid · ${esc(result.duplicate_rows ?? 0)} duplicates · ${esc(result.rejected_rows)} rejected</b><div class="list-row-meta">Headers: ${esc(result.headers.join(", "))}</div><p>${esc(JSON.stringify(result.preview, null, 2))}</p>${result.errors.length ? `<p>${esc(result.errors.map(error => `Row ${error.row_number} · ${error.field_name}: ${error.explanation}`).join("\n"))}</p>` : ""}</div>`;
      $("csv-import").disabled = result.valid_rows < 1;
    } catch (error) { output.textContent = `Preview failed: ${error.message}`; }
  });
  $("csv-import-form").addEventListener("submit", async event => {
    event.preventDefault();
    if (!csvPreviewKey || csvPreviewKey !== csvCurrentKey()) { $("csv-preview-result").textContent = "Preview this exact file and mapping before importing."; $("csv-import").disabled = true; return; }
    const form = new FormData(); form.append("file", $("csv-file").files[0]); form.append("request_type", $("csv-request-type").value); form.append("mapping", $("csv-mapping").value);
    $("csv-preview-result").textContent = "Importing validated rows…";
    try {
      const result = await api("/api/v1/imports", { method: "POST", body: form });
      csvPreviewKey = null; $("csv-import").disabled = true;
      $("csv-preview-result").textContent = `Import ${result.status}: ${result.inserted_rows} imported, ${result.duplicate_rows ?? result.skipped_rows} duplicates, ${result.rejected_rows} rejected.`;
      await Promise.all([loadImportHistory(), loadRequests()]);
    } catch (error) { $("csv-preview-result").textContent = `Import failed: ${error.message}`; }
  });
  document.querySelectorAll('[data-view-tab="workflows"]').forEach(button => button.addEventListener("click", () => loadWorkflows().catch(error => { $("workflow-list").textContent = error.message; })));
  document.querySelectorAll('[data-view-tab="imports"]').forEach(button => button.addEventListener("click", () => loadImportHistory().catch(error => { $("imports-list").textContent = error.message; })));
  document.querySelectorAll('[data-view-tab="analysis"]').forEach(button => button.addEventListener("click", checkLlmProvider));
})();
