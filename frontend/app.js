(() => {
  const SECTION_META = {
    overview: { title: "Overview", subtitle: "Autonomous planning, multi-tool execution, and adaptive recovery" },
    create: { title: "Create New Task", subtitle: "Describe any complex goal in natural language" },
    workspace: { title: "Agent Workspace", subtitle: "Live execution plan, human approvals, tool telemetry & deliverables" },
    analytics: { title: "Usage & Analytics", subtitle: "Real-time execution, Gemini token usage, retry, and tool metrics" },
    history: { title: "Execution History", subtitle: "Inspect past autonomous runs, outcomes, and artifacts" },
    tools: { title: "Tools & Integrations", subtitle: "Internal agent tools and live execution audit logs" },
    settings: { title: "Settings", subtitle: "AI engine status, Google Cloud integrations, and safety guardrails" },
  };

  const state = {
    currentSection: "overview",
    activeRunId: null,
    snapshot: null,
    lastRenderSignature: "",
    eventSource: null,
    pollTimer: null,
    activeLogTab: "events",
    firebaseToken: null,
    firebaseAuth: null,
  };

  // --- Helpers ---
  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function formatTime(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch {
      return iso;
    }
  }

  function showToast(msg) {
    const container = document.getElementById("toast-container");
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    container.appendChild(el);
    setTimeout(() => el.remove(), 3500);
  }

  function bindKeyboardActivation(container, selector, callback) {
    container.querySelectorAll(selector).forEach((el) => {
      el.addEventListener("click", () => callback(el));
      el.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          callback(el);
        }
      });
    });
  }

  async function apiFetch(url, options = {}) {
    const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    if (state.firebaseToken) {
      headers.Authorization = `Bearer ${state.firebaseToken}`;
    }
    const res = await fetch(url, { ...options, headers });
    if (!res.ok) {
      let detail = `Request failed (${res.status})`;
      try {
        const err = await res.json();
        if (Array.isArray(err.detail)) {
          detail = err.detail.map((d) => d.msg).join("; ");
        } else if (err.detail) {
          detail = err.detail;
        }
      } catch {}
      throw new Error(detail);
    }
    return res.json();
  }

  // --- Navigation ---
  function switchSection(sectionId) {
    state.currentSection = sectionId;
    document.querySelectorAll(".view-section").forEach((el) => el.classList.remove("active"));
    document.getElementById(`section-${sectionId}`)?.classList.add("active");

    document.querySelectorAll(".nav-item").forEach((btn) => {
      const isActive = btn.dataset.section === sectionId;
      btn.classList.toggle("active", isActive);
      if (isActive) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });

    const meta = SECTION_META[sectionId] || SECTION_META.overview;
    document.getElementById("page-title").textContent = meta.title;
    document.getElementById("page-subtitle").textContent = meta.subtitle;

    const sidebar = document.getElementById("sidebar");
    sidebar.classList.remove("open");
    document.getElementById("mobile-menu-btn").setAttribute("aria-expanded", "false");

    if (sectionId === "overview") loadOverview();
    if (sectionId === "analytics") loadAnalytics();
    if (sectionId === "history") loadHistory();
    if (sectionId === "tools") loadTools();
    if (sectionId === "settings") loadSettings();
  }

  // --- Firebase Auth (Optional Google Sign-In when configured) ---
  function loadExternalScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = resolve;
      s.onerror = reject;
      document.head.appendChild(s);
    });
  }

  async function initAuth() {
    try {
      const cfg = await apiFetch("/api/auth/config");
      const authLabel = document.getElementById("sidebar-auth-text");
      authLabel.textContent = `Operator: ${cfg.current_user.email}`;

      if (!cfg.firebase_configured || !cfg.firebase_web_config) {
        return;
      }

      await loadExternalScript("https://www.gstatic.com/firebasejs/10.14.1/firebase-app-compat.js");
      await loadExternalScript("https://www.gstatic.com/firebasejs/10.14.1/firebase-auth-compat.js");

      if (!window.firebase) return;
      if (!window.firebase.apps.length) {
        window.firebase.initializeApp(cfg.firebase_web_config);
      }
      const auth = window.firebase.auth();
      state.firebaseAuth = auth;

      const signInBtn = document.getElementById("firebase-signin-btn");
      const signOutBtn = document.getElementById("firebase-signout-btn");

      auth.onAuthStateChanged(async (user) => {
        if (user) {
          state.firebaseToken = await user.getIdToken();
          authLabel.textContent = `Signed in: ${user.email || user.uid}`;
          signInBtn.classList.add("hidden");
          signOutBtn.classList.remove("hidden");
        } else {
          state.firebaseToken = null;
          authLabel.textContent = cfg.auth_required ? "Sign in required" : "Operator: local_operator";
          signInBtn.classList.remove("hidden");
          signOutBtn.classList.add("hidden");
        }
      });

      signInBtn.addEventListener("click", async () => {
        try {
          const provider = new window.firebase.auth.GoogleAuthProvider();
          await auth.signInWithPopup(provider);
          showToast("Signed in with Google Firebase Auth!");
          loadOverview();
        } catch (err) {
          showToast(`Sign-in error: ${err.message}`);
        }
      });

      signOutBtn.addEventListener("click", async () => {
        await auth.signOut();
        showToast("Signed out.");
      });
    } catch {
      // Safe fallback to local operator mode
    }
  }

  // --- Health & Mode Indicator ---
  async function loadHealth() {
    try {
      const data = await apiFetch("/api/health");
      const isLive = data.mode === "gemini";
      const label = isLive ? "LIVE GEMINI" : "DEMO MODE";
      document.getElementById("topbar-mode-badge").textContent = label;
      document.getElementById("sidebar-mode-text").textContent = isLive ? "Gemini API Connected" : "Demo Engine Active";
      document.getElementById("sidebar-model-text").textContent = isLive ? data.gemini_model : "Simulated Agent Mode";
      document.getElementById("sidebar-mode-dot").classList.toggle("demo", !isLive);
    } catch (err) {
      showToast(`Health check error: ${err.message}`);
    }
  }

  // --- Overview ---
  async function loadOverview() {
    try {
      const data = await apiFetch("/api/overview");
      const s = data.stats;
      document.getElementById("kpi-total-runs").textContent = s.total_runs;
      document.getElementById("kpi-active-runs").textContent = `${s.active_runs} active`;
      document.getElementById("kpi-completed-steps").textContent = s.completed_steps;
      document.getElementById("kpi-total-steps").textContent = `of ${s.total_steps} planned`;
      document.getElementById("kpi-tool-calls").textContent = s.total_tool_calls;
      const pct = s.total_tool_calls ? Math.round((s.successful_tool_calls / s.total_tool_calls) * 100) : 100;
      document.getElementById("kpi-tool-success").textContent = `${pct}% reliability`;
      document.getElementById("kpi-completed-runs").textContent = s.completed_runs;
      document.getElementById("kpi-failed-runs").textContent = `${s.failed_runs} failed`;

      const runsEl = document.getElementById("overview-runs-list");
      if (!data.recent_runs.length) {
        runsEl.innerHTML = `<div class="empty-state">No runs yet. Launch the Hackathon Demo Scenario above!</div>`;
      } else {
        runsEl.innerHTML = data.recent_runs
          .slice(0, 5)
          .map(
            (r) => `
            <div class="list-row" tabindex="0" role="button" data-open-run="${escapeHtml(r.id)}" aria-label="Open run ${escapeHtml(r.goal)}">
              <div>
                <div class="list-row-title">${escapeHtml(r.goal)}</div>
                <div class="list-row-sub">${escapeHtml(r.id)} · ${r.metrics.completed_steps}/${r.metrics.total_steps} steps · ${formatTime(r.created_at)}</div>
              </div>
              <span class="status-badge status-${escapeHtml(r.status)}">${escapeHtml(r.status.replace("_", " "))}</span>
            </div>`
          )
          .join("");
        bindKeyboardActivation(runsEl, "[data-open-run]", (row) => openRunInWorkspace(row.dataset.openRun));
      }

      const logsEl = document.getElementById("overview-tools-list");
      if (!data.recent_tool_logs.length) {
        logsEl.innerHTML = `<div class="empty-state">Tool execution telemetry will appear here once an agent runs.</div>`;
      } else {
        logsEl.innerHTML = data.recent_tool_logs
          .slice(0, 5)
          .map(
            (l) => `
            <div class="list-row" tabindex="0" role="button" data-open-run="${escapeHtml(l.run_id)}" aria-label="Inspect tool call ${escapeHtml(l.tool_name)}">
              <div>
                <div class="list-row-title">${escapeHtml(l.tool_name)}.${escapeHtml(l.tool_action)}()</div>
                <div class="list-row-sub">${escapeHtml(l.step_key)} · ${l.duration_ms} ms · ${formatTime(l.created_at)}</div>
              </div>
              <span class="status-badge status-${escapeHtml(l.status)}">${escapeHtml(l.status)}</span>
            </div>`
          )
          .join("");
        bindKeyboardActivation(logsEl, "[data-open-run]", (row) => openRunInWorkspace(row.dataset.openRun));
      }
    } catch (err) {
      showToast(`Failed to load overview: ${err.message}`);
    }
  }

  // --- Analytics ---
  function renderBarRow(label, valueLabel, pct, toneClass = "") {
    const safePct = Math.max(2, Math.min(100, Math.round(pct)));
    return `
      <div class="bar-row">
        <div class="bar-head">
          <span>${escapeHtml(label)}</span>
          <strong>${escapeHtml(valueLabel)}</strong>
        </div>
        <div class="bar-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${safePct}">
          <div class="bar-fill ${toneClass}" style="width: ${pct > 0 ? safePct : 0}%"></div>
        </div>
      </div>
    `;
  }

  async function loadAnalytics() {
    try {
      const a = await apiFetch("/api/analytics");
      document.getElementById("an-tasks-total").textContent = a.tasks.total;
      document.getElementById("an-tasks-breakdown").textContent =
        `${a.tasks.completed} completed · ${a.tasks.pending} pending · ${a.tasks.failed} failed`;

      document.getElementById("an-llm-requests").textContent = a.llm.total_requests;
      document.getElementById("an-llm-tokens").textContent =
        `${a.llm.total_tokens} tokens (${a.llm.gemini_requests} Gemini live)`;

      document.getElementById("an-avg-duration").textContent = `${a.runs.avg_execution_ms} ms`;
      document.getElementById("an-avg-llm").textContent = `Avg planner: ${a.llm.avg_latency_ms} ms`;

      document.getElementById("an-retries").textContent = a.tasks.retry_count;
      document.getElementById("an-errors").textContent =
        `${a.llm.api_errors} API errors · ${a.tools.errors} tool errors`;

      document.getElementById("an-replan-badge").textContent = `${a.runs.replan_count} replans`;
      document.getElementById("an-tool-total-badge").textContent = `${a.tools.total_calls} calls`;

      const totalTasks = Math.max(1, a.tasks.total);
      document.getElementById("an-task-chart").innerHTML = [
        renderBarRow("Completed Tasks", `${a.tasks.completed} / ${a.tasks.total}`, (a.tasks.completed / totalTasks) * 100, "success"),
        renderBarRow("Pending / Active Tasks", `${a.tasks.pending} / ${a.tasks.total}`, (a.tasks.pending / totalTasks) * 100, "info"),
        renderBarRow("Adapted / Governance Skipped", `${a.tasks.adapted} / ${a.tasks.total}`, (a.tasks.adapted / totalTasks) * 100, "warning"),
        renderBarRow("Failed Tasks (Before Recovery)", `${a.tasks.failed} / ${a.tasks.total}`, (a.tasks.failed / totalTasks) * 100, "danger"),
      ].join("");

      const toolContainer = document.getElementById("an-tool-chart");
      if (!a.tools.breakdown.length) {
        toolContainer.innerHTML = `<div class="empty-state">No tool executions recorded yet.</div>`;
      } else {
        const maxCalls = Math.max(1, ...a.tools.breakdown.map((t) => t.calls));
        toolContainer.innerHTML = a.tools.breakdown
          .map((t) => {
            const successRate = t.calls ? Math.round((t.successes / t.calls) * 100) : 100;
            return renderBarRow(
              `${t.tool_name}`,
              `${t.calls} calls · ${successRate}% ok · ${t.avg_ms} ms avg`,
              (t.calls / maxCalls) * 100
            );
          })
          .join("");
      }

      const runsContainer = document.getElementById("an-runs-chart");
      if (!a.recent_runs.length) {
        runsContainer.innerHTML = `<div class="empty-state">Run at least one autonomous workflow to populate duration telemetry.</div>`;
      } else {
        const maxDur = Math.max(1, ...a.recent_runs.map((r) => r.duration_ms || 0));
        runsContainer.innerHTML = a.recent_runs
          .map((r) =>
            renderBarRow(
              `${r.id} — ${r.goal.slice(0, 62)}${r.goal.length > 62 ? "..." : ""}`,
              `${r.duration_ms} ms (${r.steps_done}/${r.steps_total} steps, ${r.status})`,
              ((r.duration_ms || 0) / maxDur) * 100,
              r.status === "completed" ? "success" : r.status === "failed" ? "danger" : "info"
            )
          )
          .join("");
      }
    } catch (err) {
      showToast(`Analytics error: ${err.message}`);
    }
  }

  // --- Presets ---
  async function loadPresets() {
    try {
      const data = await apiFetch("/api/presets");
      const container = document.getElementById("presets-container");
      container.innerHTML = data.presets
        .map(
          (p) => `
          <div class="preset-card" tabindex="0" role="button" data-goal="${escapeHtml(p.goal)}" aria-label="Load template ${escapeHtml(p.title)}">
            <div class="preset-top">
              <div class="preset-title">${escapeHtml(p.title)}</div>
              <span class="badge badge-accent">${escapeHtml(p.badge)}</span>
            </div>
            <div class="preset-desc">${escapeHtml(p.description)}</div>
          </div>`
        )
        .join("");

      bindKeyboardActivation(container, ".preset-card", (card) => {
        document.getElementById("goal-input").value = card.dataset.goal;
        document.getElementById("goal-error").classList.add("hidden");
        showToast("Goal template loaded into input!");
      });
    } catch (err) {
      showToast(`Failed to load presets: ${err.message}`);
    }
  }

  // --- Launch Run ---
  async function launchRun(goal, requireApproval, simulateFailure, contextData = "", sourceUrl = "", useLiveWeb = true) {
    const errorBox = document.getElementById("goal-error");
    errorBox?.classList.add("hidden");
    try {
      const snapshot = await apiFetch("/api/runs", {
        method: "POST",
        body: JSON.stringify({
          goal,
          context_data: contextData,
          source_url: sourceUrl,
          use_live_web: useLiveWeb,
          require_approval: requireApproval,
          simulate_failure: simulateFailure,
          auto_start: true,
        }),
      });
      showToast("Autonomous agent launched!");
      openRunInWorkspace(snapshot.run.id, snapshot);
    } catch (err) {
      if (errorBox && state.currentSection === "create") {
        errorBox.textContent = err.message;
        errorBox.classList.remove("hidden");
      }
      showToast(`Launch blocked: ${err.message}`);
    }
  }

  function runCollegeDemo() {
    const requireApproval = document.getElementById("opt-require-approval")?.checked ?? true;
    launchRun(
      "Organize a college technical event and prepare a complete execution plan.",
      requireApproval,
      false
    );
  }

  // --- Live Streaming & Workspace ---
  function stopLiveStream() {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function openRunInWorkspace(runId, initialSnapshot = null) {
    state.activeRunId = runId;
    state.lastRenderSignature = "";
    switchSection("workspace");
    if (initialSnapshot) {
      renderWorkspace(initialSnapshot);
    } else {
      try {
        const snap = await apiFetch(`/api/runs/${runId}`);
        renderWorkspace(snap);
      } catch (err) {
        showToast(err.message);
        return;
      }
    }
    startLiveStream(runId);
  }

  function startLiveStream(runId) {
    stopLiveStream();
    const es = new EventSource(`/api/runs/${runId}/stream`);
    state.eventSource = es;

    es.addEventListener("snapshot", (ev) => {
      try {
        const snap = JSON.parse(ev.data);
        if (snap.run.id === state.activeRunId) {
          renderWorkspace(snap);
        }
      } catch {}
    });

    es.addEventListener("done", () => {
      stopLiveStream();
      loadOverview();
    });

    es.onerror = () => {
      if (state.eventSource) {
        state.eventSource.close();
        state.eventSource = null;
      }
      if (!state.pollTimer) {
        state.pollTimer = setInterval(async () => {
          if (!state.activeRunId) return;
          try {
            const snap = await apiFetch(`/api/runs/${state.activeRunId}`);
            renderWorkspace(snap);
            if (["completed", "failed", "cancelled"].includes(snap.run.status)) {
              stopLiveStream();
            }
          } catch {}
        }, 900);
      }
    };
  }

  function renderWorkspace(snap) {
    const signature = `${snap.run.id}|${snap.run.status}|${snap.run.updated_at}|${snap.events.length}|${snap.tool_logs.length}|${snap.artifacts.length}`;
    if (signature === state.lastRenderSignature) {
      return;
    }
    state.lastRenderSignature = signature;
    state.snapshot = snap;

    const { run, steps, metrics, pending_approval, tool_logs, artifacts, events } = snap;

    document.getElementById("workspace-empty").classList.add("hidden");
    document.getElementById("workspace-active").classList.remove("hidden");

    const isTerminal = ["completed", "failed", "cancelled"].includes(run.status);
    document.getElementById("nav-live-pill").classList.toggle("hidden", isTerminal);

    const statusBadge = document.getElementById("ws-status-badge");
    statusBadge.textContent = run.status.replace("_", " ");
    statusBadge.className = `status-badge status-${run.status}`;

    document.getElementById("ws-mode-badge").textContent = run.mode === "gemini" ? "GEMINI LIVE" : "DEMO MODE";
    document.getElementById("ws-run-id").textContent = run.id;
    document.getElementById("ws-goal-title").textContent = run.goal;
    document.getElementById("ws-final-summary").textContent = run.final_summary || run.error_message || "";

    const total = Math.max(1, metrics.total_steps);
    const doneCount = metrics.completed_steps + metrics.adapted_steps;
    const pct = run.status === "completed" ? 100 : Math.min(100, Math.round((doneCount / total) * 100));
    document.getElementById("ws-progress-fill").style.width = `${pct}%`;
    document.getElementById("ws-progressbar").setAttribute("aria-valuenow", String(pct));

    document.getElementById("ws-current-step").textContent = run.current_step_key || (isTerminal ? "Done" : "Initializing");
    document.getElementById("ws-completed-count").textContent = metrics.completed_steps;
    document.getElementById("ws-pending-count").textContent = metrics.pending_steps;
    document.getElementById("ws-failed-count").textContent = metrics.failed_steps;
    document.getElementById("ws-replan-count").textContent = run.replan_count;
    document.getElementById("ws-tool-count").textContent = metrics.tool_calls;

    document.getElementById("btn-pause").disabled = isTerminal || run.status === "paused";
    document.getElementById("btn-resume").disabled = isTerminal || run.status !== "paused";
    document.getElementById("btn-cancel").disabled = isTerminal;

    const aprBanner = document.getElementById("ws-approval-banner");
    if (pending_approval && !isTerminal) {
      aprBanner.classList.remove("hidden");
      document.getElementById("apr-title").textContent = pending_approval.title;
      document.getElementById("apr-tool-badge").textContent = `${pending_approval.tool_name}.${pending_approval.tool_action}`;
      document.getElementById("apr-reason").textContent = pending_approval.reason;
      document.getElementById("apr-payload").textContent = JSON.stringify(pending_approval.payload_preview, null, 2);
      aprBanner.dataset.approvalId = pending_approval.id;
    } else {
      aprBanner.classList.add("hidden");
      delete aprBanner.dataset.approvalId;
    }

    const u = run.understanding || {};
    const uBody = document.getElementById("ws-understanding-body");
    if (!u.objective) {
      uBody.innerHTML = `<div class="empty-state">Understanding goal &amp; extracting deliverables...</div>`;
      document.getElementById("ws-complexity-badge").textContent = "ANALYZING";
    } else {
      document.getElementById("ws-complexity-badge").textContent = `${u.complexity || "medium"} complexity`;
      uBody.innerHTML = `
        <div>
          <div class="u-block-title">Category</div>
          <div>${escapeHtml(u.category)}</div>
        </div>
        <div>
          <div class="u-block-title">Execution Strategy</div>
          <div class="muted">${escapeHtml(u.strategy)}</div>
        </div>
        <div>
          <div class="u-block-title">Target Deliverables</div>
          <div class="u-tags">
            ${(u.deliverables || []).map((d) => `<span class="u-tag">${escapeHtml(d)}</span>`).join("")}
          </div>
        </div>
        ${
          (u.constraints || []).length
            ? `<div>
                <div class="u-block-title">Guardrails &amp; Constraints</div>
                <div class="muted">${u.constraints.map((c) => `• ${escapeHtml(c)}`).join("<br/>")}</div>
              </div>`
            : ""
        }
      `;
    }

    document.getElementById("ws-plan-count").textContent = `${steps.length} steps`;
    const stepsEl = document.getElementById("ws-steps-list");
    if (!steps.length) {
      stepsEl.innerHTML = `<div class="empty-state">Planner is decomposing the goal into executable steps...</div>`;
    } else {
      stepsEl.innerHTML = steps
        .map((st) => {
          const isCurrent = st.step_key === run.current_step_key && !isTerminal;
          const isAdapted = st.step_key.includes("_adapted");
          const deps = (st.depends_on || []).length ? `Depends on: ${st.depends_on.join(", ")}` : "Root step";
          return `
            <div class="step-card ${isCurrent ? "active-step" : ""} ${isAdapted ? "adapted-step" : ""}">
              <div class="step-top">
                <div class="step-title-wrap">
                  <span class="step-key">${escapeHtml(st.step_key)}</span>
                  <span class="step-title">${escapeHtml(st.title)}</span>
                </div>
                <span class="status-badge status-${escapeHtml(st.status)}">${escapeHtml(st.status.replace("_", " "))}</span>
              </div>
              <div class="step-desc">${escapeHtml(st.description)}</div>
              <div class="step-meta">
                <span class="priority-${escapeHtml(st.priority)}">${escapeHtml(st.priority)}</span>
                <span class="tool-chip">${escapeHtml(st.tool_name)}.${escapeHtml(st.tool_action)}</span>
                <span class="muted">${escapeHtml(deps)}</span>
                ${st.requires_approval ? `<span class="badge badge-warning">Approval Gate</span>` : ""}
                ${st.retry_count > 0 ? `<span class="badge badge-subtle">Retries: ${st.retry_count}</span>` : ""}
              </div>
              ${st.error_message ? `<div class="step-error-msg">⚠ ${escapeHtml(st.error_message)}</div>` : ""}
            </div>
          `;
        })
        .join("");
    }

    renderLogs(events, tool_logs);

    document.getElementById("ws-artifacts-count").textContent = `${artifacts.length} artifacts`;
    const artEl = document.getElementById("ws-artifacts-list");
    if (!artifacts.length) {
      artEl.innerHTML = `<div class="empty-state">Deliverables (checklists, schedules, invitations, reports) will appear here as steps finish.</div>`;
    } else {
      artEl.innerHTML = artifacts
        .map(
          (a) => `
          <div class="artifact-card">
            <div class="artifact-head">
              <div>
                <span class="badge badge-accent">${escapeHtml(a.artifact_type)}</span>
                <span class="artifact-title" style="margin-left:8px;">${escapeHtml(a.title)}</span>
              </div>
              <div style="display:flex; gap:6px;">
                <button type="button" class="btn btn-secondary btn-xs download-artifact-btn" data-artifact-id="${escapeHtml(a.id)}">↓ .md</button>
                <button type="button" class="btn btn-secondary btn-xs copy-artifact-btn" data-artifact-id="${escapeHtml(a.id)}">Copy</button>
              </div>
            </div>
            <pre class="artifact-content">${escapeHtml(a.content)}</pre>
          </div>`
        )
        .join("");
      artEl.querySelectorAll(".copy-artifact-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const item = artifacts.find((x) => x.id === btn.dataset.artifactId);
          if (item) {
            await navigator.clipboard.writeText(item.content);
            showToast(`Copied "${item.title}" to clipboard!`);
          }
        });
      });
      artEl.querySelectorAll(".download-artifact-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const item = artifacts.find((x) => x.id === btn.dataset.artifactId);
          if (item) {
            const blob = new Blob([item.content], { type: "text/markdown;charset=utf-8" });
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = `${item.artifact_type}-${item.step_key}.md`;
            a.click();
            URL.revokeObjectURL(url);
          }
        });
      });
    }
  }

  function renderLogs(events, toolLogs) {
    const eventsEl = document.getElementById("ws-events-feed");
    const toolsEl = document.getElementById("ws-tools-feed");
    const counter = document.getElementById("ws-log-counter");

    eventsEl.innerHTML = events.length
      ? [...events]
          .reverse()
          .map(
            (e) => `
            <div class="log-entry">
              <div class="log-top">
                <span class="log-type">${escapeHtml(e.event_type)}</span>
                <span class="log-time">${formatTime(e.created_at)}</span>
              </div>
              <div>${escapeHtml(e.message)}</div>
            </div>`
          )
          .join("")
      : `<div class="empty-state">No events yet.</div>`;

    toolsEl.innerHTML = toolLogs.length
      ? toolLogs
          .map(
            (l) => `
            <div class="log-entry">
              <div class="log-top">
                <span class="log-type">${escapeHtml(l.tool_name)}.${escapeHtml(l.tool_action)} (${escapeHtml(l.step_key)})</span>
                <span class="status-badge status-${escapeHtml(l.status)}">${escapeHtml(l.status)} · ${l.duration_ms}ms</span>
              </div>
              <div class="muted">${l.error_message ? escapeHtml(l.error_message) : escapeHtml(JSON.stringify(l.output).slice(0, 180))}</div>
            </div>`
          )
          .join("")
      : `<div class="empty-state">No tool calls recorded yet.</div>`;

    counter.textContent =
      state.activeLogTab === "events" ? `${events.length} events` : `${toolLogs.length} tool calls`;
  }

  // --- History ---
  async function loadHistory() {
    try {
      const data = await apiFetch("/api/runs");
      const tbody = document.getElementById("history-table-body");
      if (!data.runs.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No runs recorded yet.</td></tr>`;
        return;
      }
      tbody.innerHTML = data.runs
        .map(
          (r) => `
          <tr>
            <td class="mono-id">${escapeHtml(r.id)}</td>
            <td>${escapeHtml(r.goal)}</td>
            <td><span class="badge badge-subtle">${escapeHtml(r.mode)}</span></td>
            <td><span class="status-badge status-${escapeHtml(r.status)}">${escapeHtml(r.status.replace("_", " "))}</span></td>
            <td>${r.metrics.completed_steps}/${r.metrics.total_steps} steps</td>
            <td class="muted">${r.duration_ms ? `${r.duration_ms} ms` : "—"}</td>
            <td><button type="button" class="btn btn-secondary btn-xs" data-history-open="${escapeHtml(r.id)}">Inspect</button></td>
          </tr>`
        )
        .join("");

      tbody.querySelectorAll("[data-history-open]").forEach((btn) => {
        btn.addEventListener("click", () => openRunInWorkspace(btn.dataset.historyOpen));
      });
    } catch (err) {
      showToast(`History load failed: ${err.message}`);
    }
  }

  // --- Tools & Integrations ---
  async function loadTools() {
    try {
      const data = await apiFetch("/api/tools");
      const grid = document.getElementById("tools-cards-grid");
      grid.innerHTML = data.tools
        .map(
          (t) => `
          <div class="tool-card glass">
            <div class="card-header" style="margin-bottom:4px;">
              <h3>${escapeHtml(t.display_name)}</h3>
              <span class="status-badge status-completed">${escapeHtml(t.status)}</span>
            </div>
            <div class="mono-id">${escapeHtml(t.name)}</div>
            <p class="muted">${escapeHtml(t.description)}</p>
            <div class="u-tags">
              ${t.actions.map((a) => `<span class="u-tag">${escapeHtml(a)}</span>`).join("")}
            </div>
            <div class="muted" style="margin-top:auto;">
              Safety: ${t.external_impact ? "External impact (Approval Gate)" : "Internal sandboxed tool"}
            </div>
          </div>`
        )
        .join("");

      const logList = document.getElementById("global-tool-logs");
      logList.innerHTML = data.recent_logs.length
        ? data.recent_logs
            .map(
              (l) => `
              <div class="log-entry">
                <div class="log-top">
                  <span class="log-type">${escapeHtml(l.run_id)} · ${escapeHtml(l.tool_name)}.${escapeHtml(l.tool_action)}</span>
                  <span class="status-badge status-${escapeHtml(l.status)}">${escapeHtml(l.status)} · ${l.duration_ms}ms</span>
                </div>
                <div class="muted">${l.error_message ? escapeHtml(l.error_message) : escapeHtml(JSON.stringify(l.output).slice(0, 200))}</div>
              </div>`
            )
            .join("")
        : `<div class="empty-state">No global tool logs recorded yet.</div>`;
    } catch (err) {
      showToast(`Failed to load tools: ${err.message}`);
    }
  }

  // --- Settings ---
  async function loadSettings() {
    try {
      const data = await apiFetch("/api/settings");
      const env = data.environment;
      const rt = data.runtime;
      const integ = data.integrations || {};
      const fb = integ.firebase_auth || {};
      const fs = integ.cloud_firestore || {};

      document.getElementById("settings-mode-badge").textContent = env.mode === "gemini" ? "GEMINI LIVE" : "DEMO MODE";
      document.getElementById("settings-env-info").innerHTML = `
        <div class="info-row"><span>Active AI Mode</span><strong>${escapeHtml(env.mode.toUpperCase())}</strong></div>
        <div class="info-row"><span>Gemini API Key Configured</span><strong>${env.gemini_configured ? "Yes (Server Env)" : "No (Demo Mode Fallback)"}</strong></div>
        <div class="info-row"><span>Configured Gemini Model</span><strong>${escapeHtml(env.gemini_model)}</strong></div>
        <div class="info-row"><span>Firebase Auth</span><strong>${fb.configured ? "Configured" : "Not Configured"}</strong></div>
        <div class="info-row"><span>Cloud Firestore Sync</span><strong>${fs.configured ? "Active" : "Local SQLite Only"}</strong></div>
        <div class="info-row"><span>Rate Limit (Runs / min)</span><strong>${escapeHtml(env.rate_limit_runs_per_min)}</strong></div>
        <div class="info-row"><span>SQLite Database</span><strong>${escapeHtml(env.database)}</strong></div>
        <div class="info-row"><span>Security Policy</span><span class="muted">${escapeHtml(env.api_key_security)}</span></div>
      `;

      document.getElementById("set-require-approval").checked = Boolean(rt.require_approval_default);
      document.getElementById("set-max-retries").value = rt.max_step_retries;
      document.getElementById("set-max-replans").value = rt.max_replan_cycles;
      document.getElementById("set-step-delay").value = rt.step_delay_sec;
    } catch (err) {
      showToast(`Settings load error: ${err.message}`);
    }
  }

  // --- Event Listeners ---
  function bindEvents() {
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchSection(btn.dataset.section));
    });
    document.querySelectorAll("[data-goto]").forEach((btn) => {
      btn.addEventListener("click", () => switchSection(btn.dataset.goto));
    });

    const mobileBtn = document.getElementById("mobile-menu-btn");
    const sidebar = document.getElementById("sidebar");
    mobileBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const open = sidebar.classList.toggle("open");
      mobileBtn.setAttribute("aria-expanded", String(open));
    });

    document.addEventListener("click", (ev) => {
      if (sidebar.classList.contains("open") && !sidebar.contains(ev.target) && ev.target !== mobileBtn) {
        sidebar.classList.remove("open");
        mobileBtn.setAttribute("aria-expanded", "false");
      }
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && sidebar.classList.contains("open")) {
        sidebar.classList.remove("open");
        mobileBtn.setAttribute("aria-expanded", "false");
        mobileBtn.focus();
      }
    });

    document.getElementById("quick-demo-btn").addEventListener("click", runCollegeDemo);
    document.getElementById("hero-launch-demo-btn").addEventListener("click", runCollegeDemo);
    document.getElementById("ws-run-demo-btn").addEventListener("click", runCollegeDemo);
    document.getElementById("hero-custom-goal-btn").addEventListener("click", () => switchSection("create"));

    document.getElementById("context-file-input")?.addEventListener("change", (ev) => {
      const file = ev.target.files?.[0];
      if (!file) return;
      if (file.size > 100 * 1024) {
        showToast("File too large (max 100 KB).");
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        document.getElementById("context-input").value = String(reader.result || "").slice(0, 15000);
        showToast(`Loaded "${file.name}" into Real-World Data Input!`);
      };
      reader.readAsText(file);
    });

    document.getElementById("goal-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const goal = document.getElementById("goal-input").value.trim();
      const errorBox = document.getElementById("goal-error");
      if (goal.length < 5) {
        errorBox.textContent = "Please enter a goal of at least 5 characters.";
        errorBox.classList.remove("hidden");
        return;
      }
      const reqApproval = document.getElementById("opt-require-approval").checked;
      const simFail = document.getElementById("opt-simulate-failure").checked;
      const liveWeb = document.getElementById("opt-live-web")?.checked ?? true;
      const contextData = document.getElementById("context-input")?.value || "";
      const sourceUrl = document.getElementById("source-url-input")?.value.trim() || "";
      await launchRun(goal, reqApproval, simFail, contextData, sourceUrl, liveWeb);
    });

    document.getElementById("btn-pause").addEventListener("click", async () => {
      if (!state.activeRunId) return;
      const snap = await apiFetch(`/api/runs/${state.activeRunId}/pause`, { method: "POST" });
      renderWorkspace(snap);
      showToast("Agent execution paused.");
    });

    document.getElementById("btn-resume").addEventListener("click", async () => {
      if (!state.activeRunId) return;
      const snap = await apiFetch(`/api/runs/${state.activeRunId}/resume`, { method: "POST" });
      renderWorkspace(snap);
      showToast("Agent execution resumed.");
    });

    document.getElementById("btn-cancel").addEventListener("click", async () => {
      if (!state.activeRunId) return;
      const snap = await apiFetch(`/api/runs/${state.activeRunId}/cancel`, { method: "POST" });
      renderWorkspace(snap);
      showToast("Workflow cancelled.");
    });

    async function handleApprovalDecision(decision) {
      const banner = document.getElementById("ws-approval-banner");
      const approvalId = banner.dataset.approvalId;
      if (!state.activeRunId || !approvalId) return;
      const note = document.getElementById("apr-note-input").value.trim();
      try {
        const snap = await apiFetch(`/api/runs/${state.activeRunId}/approvals/${approvalId}`, {
          method: "POST",
          body: JSON.stringify({ decision, note }),
        });
        document.getElementById("apr-note-input").value = "";
        renderWorkspace(snap);
        showToast(decision === "approve" ? "Action approved — resuming execution!" : "Action rejected — agent adapting plan!");
      } catch (err) {
        showToast(err.message);
      }
    }

    document.getElementById("btn-approve").addEventListener("click", () => handleApprovalDecision("approve"));
    document.getElementById("btn-reject").addEventListener("click", () => handleApprovalDecision("reject"));

    document.querySelectorAll("[data-logtab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeLogTab = btn.dataset.logtab;
        document.querySelectorAll("[data-logtab]").forEach((b) => {
          const sel = b === btn;
          b.classList.toggle("active", sel);
          b.setAttribute("aria-selected", String(sel));
        });
        document.getElementById("ws-events-feed").classList.toggle("hidden", state.activeLogTab !== "events");
        document.getElementById("ws-tools-feed").classList.toggle("hidden", state.activeLogTab !== "tools");
        if (state.snapshot) {
          renderLogs(state.snapshot.events, state.snapshot.tool_logs);
        }
      });
    });

    document.getElementById("refresh-analytics-btn").addEventListener("click", loadAnalytics);
    document.getElementById("refresh-history-btn").addEventListener("click", loadHistory);
    document.getElementById("refresh-tools-btn").addEventListener("click", loadTools);

    document.getElementById("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await apiFetch("/api/settings", {
          method: "PUT",
          body: JSON.stringify({
            require_approval_default: document.getElementById("set-require-approval").checked,
            max_step_retries: Number(document.getElementById("set-max-retries").value),
            max_replan_cycles: Number(document.getElementById("set-max-replans").value),
            step_delay_sec: Number(document.getElementById("set-step-delay").value),
          }),
        });
        const msg = document.getElementById("settings-save-msg");
        msg.textContent = "Saved!";
        setTimeout(() => (msg.textContent = ""), 2500);
        showToast("Runtime settings updated.");
      } catch (err) {
        showToast(`Save error: ${err.message}`);
      }
    });
  }

  // --- Init ---
  async function init() {
    bindEvents();
    await initAuth();
    await Promise.all([loadHealth(), loadOverview(), loadPresets()]);
  }

  init();
})();
