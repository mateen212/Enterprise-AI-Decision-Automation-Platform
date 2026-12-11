# Frontend

## Architecture

The frontend is a dependency-free, same-origin HTML, CSS, and JavaScript application. FastAPI serves these files at `/dashboard/`; tenant and platform administration use separate pages and existing API authorization. No frontend framework, package install, or asset build step is required.

- `index.html` contains the tenant workspace, sign-in form, purchase request lifecycle, approvals, and tenant administration panels.
- `platform.html` contains the separate platform administrator sign-in, organization provisioning, tenant status controls, and platform activity.
- `styles.css` defines the shared design tokens, navigation, forms, status indicators, cards, data tables, and responsive breakpoints.
- `app.js` and `platform.js` connect the existing interfaces to their respective backend APIs. Keep API authorization on the server; hidden navigation and buttons are presentation only.

The bearer token remains in JavaScript memory and is not saved in local storage, cookies, or browser databases. The pages use inline SVG icons and system font fallbacks; they do not load remote scripts, fonts, or images.

## Interface areas

The tenant workspace includes request summary, purchase request creation and search, request lifecycle evidence, the human approval queue, organization and user administration, structured purchase policy rules, knowledge document upload, PostgreSQL integration configuration, model governance, and request audit timelines where the signed-in role permits them.

The platform workspace includes tenant provisioning, active/suspended tenant management, platform audit events, and one-time bootstrap only when enabled by server configuration. It does not provide unrestricted access to tenant business data.

Both pages share a responsive sidebar shell on desktop and a collapsible navigation drawer on narrow screens. Sidebar items switch between exclusive views: only the selected view is displayed, so scrolling stays within that view until another item is selected. Tables scroll within their own containers. Forms retain labels, keyboard focus indicators, accessible status messages, and empty/loading states. Verify layouts at 1440, 1280, 768, and 390 CSS pixels when a browser is available.

## Local checks

From the repository root:

```sh
node --check frontend/app.js
node --check frontend/platform.js
```

The FastAPI static asset regression test is `test_dashboard_static_assets_are_served_same_origin` in `backend/app/tests/test_audit_monitoring_and_model_governance.py`. API and browser behavior still require their corresponding runtime checks; syntax validation alone does not prove authentication, authorization, or end-to-end workflows.
