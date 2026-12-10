(() => {
  let token = null;
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const date = value => value ? new Date(value).toLocaleString() : "—";
  const errorDetail = detail => {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map(issue => {
      const field = Array.isArray(issue?.loc) ? issue.loc.filter(part => part !== "body").join(".") : "";
      const message = typeof issue?.msg === "string" ? issue.msg : "Invalid input";
      return field ? `${field}: ${message}` : message;
    }).join("; ");
    return "";
  };

  async function request(path, options = {}) {
    const response = await fetch(path, { ...options, headers: { ...(options.headers || {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) } });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorDetail(body.detail) || `Request failed (${response.status})`);
    return body;
  }
  const json = value => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });
  const fail = error => { $("error").textContent = error.message; };

  async function enter(data) {
    token = data.access_token;
    const me = await request("/api/v1/platform/me");
    $("auth").hidden = true;
    $("admin").hidden = false;
    $("profile").textContent = me.email;
    await load();
  }
  async function load() {
    $("error").textContent = "";
    const [tenants, audit] = await Promise.all([request("/api/v1/platform/tenants"), request("/api/v1/platform/audit")]);
    $("tenants").innerHTML = tenants.length ? `<table><thead><tr><th>Organization</th><th>Identifier</th><th>Status</th><th>Provisioning</th><th>Created</th><th>Action</th></tr></thead><tbody>${tenants.map(t => `<tr><td>${esc(t.name)}</td><td>${esc(t.slug)}</td><td>${esc(t.status)}</td><td>${esc(t.provisioning_status)}</td><td>${esc(date(t.created_at))}</td><td>${t.status === "active" ? `<button class="danger" data-suspend="${esc(t.id)}">Suspend</button>` : `<button data-activate="${esc(t.id)}">Activate</button>`}</td></tr>`).join("")}</tbody></table>` : "No organizations provisioned";
    $("audit").innerHTML = audit.length ? `<table><thead><tr><th>Time</th><th>Action</th><th>Tenant</th><th>Record</th></tr></thead><tbody>${audit.map(e => `<tr><td>${esc(date(e.created_at))}</td><td>${esc(e.event_type)}</td><td>${esc(e.tenant_id || "platform")}</td><td>${esc(e.entity_id || "—")}</td></tr>`).join("")}</tbody></table>` : "No platform activity";
    document.querySelectorAll("[data-suspend]").forEach(button => button.addEventListener("click", () => changeStatus(button.dataset.suspend, "suspend")));
    document.querySelectorAll("[data-activate]").forEach(button => button.addEventListener("click", () => changeStatus(button.dataset.activate, "activate")));
  }
  async function changeStatus(id, action) {
    try { await request(`/api/v1/platform/tenants/${encodeURIComponent(id)}/${action}`, json({})); await load(); } catch (error) { fail(error); }
  }
  $("login-form").addEventListener("submit", async event => {
    event.preventDefault();
    try { await enter(await request("/api/v1/platform/login", json({ email: $("email").value, password: $("password").value }))); }
    catch (error) { token = null; fail(error); }
  });
  $("bootstrap-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const data = await request("/api/v1/platform/bootstrap", json({ bootstrap_token: $("bootstrap-token").value, email: $("bootstrap-email").value, password: $("bootstrap-password").value }));
      $("bootstrap-token").value = ""; $("bootstrap-password").value = "";
      await enter(data);
    } catch (error) { fail(error); }
  });
  $("tenant-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const result = await request("/api/v1/platform/tenants", json({
        name: $("tenant-name").value, slug: $("tenant-slug").value || null,
        timezone: $("tenant-timezone").value, locale: $("tenant-locale").value,
        first_admin_email: $("first-admin").value,
      }));
      $("invitation").hidden = false;
      $("invitation").textContent = `One-time invitation for ${result.name} (${result.first_admin_email || $("first-admin").value}): ${result.invitation_token}. Expires ${date(result.invitation_expires_at)}. Copy and deliver securely; this token is not shown again.`;
      event.target.reset(); $("tenant-timezone").value = "UTC"; $("tenant-locale").value = "en";
      await load();
    } catch (error) { fail(error); }
  });
  $("refresh").addEventListener("click", () => load().catch(fail));
  $("logout").addEventListener("click", () => { token = null; $("admin").hidden = true; $("auth").hidden = false; $("profile").textContent = ""; });
})();
