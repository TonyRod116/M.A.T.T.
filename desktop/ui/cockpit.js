/* M.A.T.T. Native Desktop Cockpit (Window 2) — backed by Tauri v2 Rust IPC, WASAPI voice & rodio single-channel playback */
(() => {
  "use strict";

  const TAURI = window.__TAURI__;
  const invoke = (cmd, args = {}) => (TAURI?.core?.invoke ? TAURI.core.invoke(cmd, args) : Promise.resolve(null));
  const listen = (ev, cb) => (TAURI?.event?.listen ? TAURI.event.listen(ev, cb) : Promise.resolve(() => {}));
  const currentWin = () => TAURI?.window?.getCurrentWindow?.();
  const REDUCE_MOTION = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const SPACE_LABEL = {
    all: "Todos",
    jarvis: "M.A.T.T.",
    roberto: "BuildApp",
    trading: "Trading",
    rato: "RaS",
    local: "Local",
  };

  const PROVIDER_LABEL = {
    openai: "Codex",
    claude: "Claude",
    gemini: "Antigravity",
    local: "Local",
  };

  const state = {
    conversations: [],
    repositories: [],
    quotas: [],
    system: null,
    memory: [],
    incidents: [],
    incidentReport: "",
    pendingAttachment: null,
    activeId: null,
    activeJobs: [],
    activePreview: [],
    secondId: null,
    secondJobs: [],
    personaFilter: "all",
    searchQuery: "",
    sidebarCollapsed: window.innerWidth <= 980,
    drawerOpen: false,
    drawerTab: "system",
    muted: false,
    listening: false,
    speaking: false,
    audioEnergy: 0,
    waveSamples: new Float32Array(28),
  };

  const $ = (id) => document.getElementById(id);

  function spaceLabel(persona, provider) {
    if (provider === "local") return SPACE_LABEL.local;
    return SPACE_LABEL[persona] || "M.A.T.T.";
  }

  function api(path, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const body = options.body !== undefined ? options.body : null;
    return invoke("gateway_request", { method, path, body });
  }

  function pushActiveContext() {
    const active = state.conversations.find((c) => c.id === state.activeId);
    invoke("set_active_context", {
      threadId: state.activeId,
      persona: active?.persona || "jarvis",
      fastMode: $("fastModeCheck").checked,
    }).catch(() => {});
  }

  function showNotice(text, isError = false, autoHideMs = 5500) {
    const el = $("noticeBanner");
    if (!text) {
      el.classList.add("hidden");
      return;
    }
    el.textContent = text;
    el.classList.toggle("error", Boolean(isError));
    el.classList.remove("hidden");
    if (autoHideMs > 0) {
      clearTimeout(el._timer);
      el._timer = setTimeout(() => el.classList.add("hidden"), autoHideMs);
    }
  }

  function escapeHtml(text) {
    return String(text || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function renderMarkdown(text) {
    const src = String(text || "");
    const parts = src.split(/```([\w-]*)\n?([\s\S]*?)```/g);
    let html = "";
    for (let i = 0; i < parts.length; i += 3) {
      const prose = parts[i] || "";
      if (prose.trim()) {
        for (const p of prose.trim().split(/\n{2,}/)) {
          let safe = escapeHtml(p);
          safe = safe.replace(/`([^`]+)`/g, "<code>$1</code>");
          safe = safe.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
          safe = safe.replace(/\n/g, "<br>");
          html += `<p>${safe}</p>`;
        }
      }
      if (i + 2 < parts.length) {
        html += `<pre><code>${escapeHtml(parts[i + 2] || "")}</code></pre>`;
      }
    }
    return html || `<p>${escapeHtml(src)}</p>`;
  }

  function uuidv4() {
    if (crypto && crypto.randomUUID) return crypto.randomUUID().toLowerCase();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
      const r = (Math.random() * 16) | 0;
      return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
    });
  }

  function speakText(text, persona = "jarvis") {
    if (state.muted || !text || !text.trim()) return;
    invoke("speak_text_cmd", { text, persona }).catch(() => {});
  }

  function setVoiceStatus(headline, caption, routeLabel) {
    if (headline) $("homeVoiceState").textContent = headline;
    if (caption !== undefined) $("homeVoiceSub").textContent = caption;
    if (routeLabel !== undefined) setRoutePill(routeLabel);
  }

  function setRoutePill(label) {
    const el = $("visorRoutePill");
    if (!el) return;
    const clean = String(label || "").trim();
    el.textContent = clean;
    el.classList.toggle("hidden", !clean);
    if (clean && !state.activeId) {
      $("composerRoute").textContent = clean;
    }
  }

  function applySidebarState() {
    $("workspaceFrame").classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
    $("sidebarToggleBtn").setAttribute("aria-expanded", state.sidebarCollapsed ? "false" : "true");
  }

  function openDrawer(tab) {
    state.drawerOpen = true;
    if (tab) state.drawerTab = tab;
    $("inspectorDrawer").classList.remove("hidden");
    $("drawerToggleBtn").setAttribute("aria-expanded", "true");
    $("telemetryBtn").classList.toggle("active", state.drawerTab === "system");
    document.querySelectorAll(".drawer-tab").forEach((el) => {
      const active = el.dataset.tab === state.drawerTab;
      el.classList.toggle("active", active);
      el.setAttribute("aria-selected", active ? "true" : "false");
    });
    renderDrawer();
  }

  function closeDrawer() {
    state.drawerOpen = false;
    $("inspectorDrawer").classList.add("hidden");
    $("drawerToggleBtn").setAttribute("aria-expanded", "false");
    $("telemetryBtn").classList.remove("active");
  }

  function renderVisorChoices(choices, instruction) {
    const box = $("visorChoices");
    const home = $("visorHome");
    box.innerHTML = "";
    if (!Array.isArray(choices) || !choices.length) {
      box.classList.add("hidden");
      if (home) home.classList.remove("has-choices");
      return;
    }
    const items = choices.slice(0, 12);
    for (let i = 0; i < items.length; i++) {
      const row = items[i];
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "choice-row";
      const sp = spaceLabel(row.persona, row.provider);
      const pr = PROVIDER_LABEL[row.provider] || row.provider;
      btn.innerHTML = `<span class="hud-choice-left"><span class="hud-choice-idx">${i + 1}</span><span class="hud-choice-title">${escapeHtml(row.title)}</span></span><small>${escapeHtml(pr === sp ? sp : `${sp} · ${pr}`)}</small>`;
      btn.addEventListener("click", async () => {
        renderVisorChoices([]);
        await openThread(row.id);
        if (instruction) await submitToThread(row.id, row.persona, instruction);
      });
      box.appendChild(btn);
    }
    box.scrollTop = 0;
    box.classList.remove("hidden");
    if (home) home.classList.add("has-choices");
  }

  function updateLocalProfileVisibility() {
    const active = state.conversations.find((c) => c.id === state.activeId);
    const show = Boolean(state.pendingAttachment) || active?.provider === "local";
    $("localProfileSelect")?.classList.toggle("hidden", !show);
  }

  function setPendingAttachment(info) {
    state.pendingAttachment = info || null;
    const chip = $("attachChip");
    if (chip) {
      if (state.pendingAttachment) {
        $("attachChipName").textContent = `📎 ${state.pendingAttachment.name}`;
        chip.classList.remove("hidden");
      } else {
        chip.classList.add("hidden");
      }
    }
    updateLocalProfileVisibility();
  }

  async function uploadAttachmentFile(file) {
    if (!file) return;
    if (file.size > 25 * 1024 * 1024) {
      showNotice("El archivo supera el límite de 25 MB.", true);
      return;
    }
    try {
      showNotice(`Subiendo ${file.name}…`, false, 3000);
      const buf = await file.arrayBuffer();
      const bytes = Array.from(new Uint8Array(buf));
      const res = await invoke("gateway_upload_attachment", { filename: file.name, bytes });
      if (res?.id) {
        setPendingAttachment(res);
        showNotice(`Adjunto listo para IA local: ${res.name}`, false, 3500);
      }
    } catch (err) {
      showNotice(String(err), true);
    }
  }

  async function exportAnswer(format, title, content) {
    try {
      const res = await api("/v1/documents/export", {
        method: "POST",
        body: { format, title, content },
      });
      if (res?.name) {
        showNotice(`Exportado a ${res.format.toUpperCase()}: ${res.name}`, false, 5000);
        const url = await invoke("gateway_export_url", { name: res.name });
        if (url && TAURI?.opener?.openUrl) await TAURI.opener.openUrl(url);
      }
    } catch (err) {
      showNotice(String(err), true);
    }
  }

  function showVisorHome() {
    state.activeId = null;
    state.activeJobs = [];
    state.activePreview = [];
    renderVisorChoices([]);
    $("visorHome").classList.remove("hidden");
    $("threadView").classList.add("hidden");
    $("topbarContext").innerHTML = "";
    setRoutePill("");
    $("composerRoute").textContent = "Enrutado automático por contexto";
    updateLocalProfileVisibility();
    pushActiveContext();
    renderThreadList();
  }

  function setConnection(online) {
    $("connDot").className = `status-dot ${online ? "online" : "offline"}`;
    $("connLabel").textContent = online ? "En línea" : "Sin conexión";
  }

  async function syncAll() {
    try {
      const [convData, statusData, sysData, memData, incData] = await Promise.all([
        api("/v1/conversations?include_local=1"),
        api("/v1/status"),
        api("/v1/system"),
        api("/v1/memory").catch(() => ({ notes: [] })),
        api("/v1/incidents").catch(() => ({ incidents: [], report_text: "" })),
      ]);
      state.conversations = convData?.conversations || [];
      state.repositories = convData?.repositories || [];
      state.quotas = statusData?.quotas || [];
      state.system = sysData || null;
      state.memory = memData?.notes || [];
      state.incidents = incData?.incidents || [];
      state.incidentReport = incData?.report_text || "";
      setConnection(Boolean(convData));
      renderTelemetry();
      renderSpaceCounts();
      renderThreadList();
      updateLocalProfileVisibility();
      if (state.activeId) await loadThread(state.activeId, { silent: true });
      if (state.drawerOpen) renderDrawer();
    } catch (err) {
      setConnection(false);
      showNotice(`Sin conexión con el servicio: ${err}`, true, 4000);
    }
  }

  function renderTelemetry() {
    const vram = state.system?.vram;
    const capa1 = state.system?.local_fast;
    const lb = state.system?.local_bridge;

    if (vram?.gpu) {
      $("gpuReadout").textContent = `5070 Ti · ${(vram.gpu.used_mb / 1024).toFixed(1)}/${(vram.gpu.total_mb / 1024).toFixed(0)} GB`;
    } else {
      $("gpuReadout").textContent = "CPU";
    }

    let worstQuota = 100;
    for (const q of state.quotas) {
      for (const w of q.windows || []) worstQuota = Math.min(worstQuota, Number(w.remaining ?? 100));
    }
    $("telemetryAlertDot").className = "telemetry-dot" + (worstQuota <= 15 ? " low" : worstQuota <= 35 ? " warn" : "");

    const parts = [];
    if (capa1?.available) {
      const lat = capa1.last_latency_ms ? ` · ${capa1.last_latency_ms} ms` : "";
      parts.push(`Capa 1 ${capa1.warm ? "caliente" : "en espera"} (0 VRAM${lat})`);
    }
    if (vram?.mode) {
      const m = { sierra_safe: "Sierra-safe", balanced_gpu: "Balanced", studio_max: "Studio Max" };
      parts.push(m[vram.mode] || vram.mode);
    }
    if (lb?.available && lb.hermes) parts.push(`Hermes ${lb.ready_count}/${lb.total_count}`);
    $("homeTelemetryLine").textContent = parts.join(" · ") || "Sistema listo";
  }

  function renderSpaceCounts() {
    const counts = { all: state.conversations.length, jarvis: 0, roberto: 0, trading: 0, rato: 0, local: 0 };
    for (const row of state.conversations) {
      if (row.provider === "local") counts.local += 1;
      if (counts[row.persona] !== undefined) counts[row.persona] += 1;
    }
    document.querySelectorAll("[data-count]").forEach((el) => {
      el.textContent = String(counts[el.dataset.count] ?? 0);
    });
  }

  function filteredConversations() {
    const q = state.searchQuery.trim().toLowerCase();
    return state.conversations.filter((row) => {
      if (state.personaFilter === "local") {
        if (row.provider !== "local") return false;
      } else if (state.personaFilter !== "all" && row.persona !== state.personaFilter) {
        return false;
      }
      if (!q) return true;
      const space = spaceLabel(row.persona, row.provider);
      const prov = PROVIDER_LABEL[row.provider] || row.provider;
      return `${row.title} ${row.project || ""} ${space} ${prov}`.toLowerCase().includes(q);
    });
  }

  function renderThreadList() {
    const list = $("threadList");
    const rows = filteredConversations();
    list.innerHTML = "";
    if (!rows.length) {
      list.innerHTML = `<div class="empty-list-note">Sin conversaciones en este filtro</div>`;
      return;
    }
    for (const row of rows) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `thread-item${row.id === state.activeId ? " selected" : ""}`;
      const provName = PROVIDER_LABEL[row.provider] || row.provider;
      const space = spaceLabel(row.persona, row.provider);
      const running = row.status === "running" || row.status === "queued";
      const meta = row.project && row.project.toLowerCase() !== space.toLowerCase()
        ? (provName === space ? `${space} · ${row.project}` : `${provName} · ${space} · ${row.project}`)
        : (provName === space ? space : `${provName} · ${space}`);
      btn.innerHTML = `
        <div class="thread-top">
          <span class="thread-title">${escapeHtml(row.title)}</span>
          ${row.unread_count > 0 || running ? '<span class="live-dot" aria-hidden="true"></span>' : ""}
        </div>
        <div class="thread-meta">${escapeHtml(meta)}</div>
        ${row.progress ? `<div class="thread-progress">${escapeHtml(row.progress)}</div>` : ""}
      `;
      btn.addEventListener("click", () => {
        openThread(row.id);
        if (window.innerWidth <= 980) {
          state.sidebarCollapsed = true;
          applySidebarState();
        }
      });
      list.appendChild(btn);
    }
  }

  async function openThread(id) {
    state.activeId = id;
    $("visorHome").classList.add("hidden");
    $("threadView").classList.remove("hidden");
    pushActiveContext();
    renderThreadList();
    await loadThread(id);
    if (state.drawerOpen && state.drawerTab === "diff") loadGitDiff(id);
  }

  async function loadThread(id, { silent = false } = {}) {
    try {
      const payload = await api(`/v1/conversations/${id}`);
      const conv = payload.conversation;
      state.activeJobs = payload.jobs || [];
      state.activePreview = payload.preview || [];
      const prov = PROVIDER_LABEL[conv.provider] || conv.provider;
      const space = spaceLabel(conv.persona, conv.provider);

      $("activeTitle").textContent = conv.title;
      $("activeSubtitle").textContent = [space, prov, conv.model_override, conv.effort_override].filter(Boolean).join(" · ");
      $("topbarContext").innerHTML = `<span class="ctx-title">${escapeHtml(space)}</span><span class="ctx-sep">·</span><span class="ctx-provider">${escapeHtml(prov)}</span>`;
      $("composerRoute").textContent = `${space} · ${conv.title} (${prov})`;
      updateLocalProfileVisibility();
      pushActiveContext();
      renderMessages(conv);

      const unreadIds = state.activeJobs.filter((j) => j.status === "completed" && j.seen === 0).map((j) => j.id);
      if (unreadIds.length) {
        api("/v1/conversations/seen", { method: "POST", body: { conversation: id, jobs: unreadIds.slice(0, 25) } }).catch(() => {});
      }
    } catch (err) {
      if (!silent) showNotice(String(err), true);
    }
  }

  function renderMessages(conv) {
    const scroll = $("messagesScroll");
    scroll.innerHTML = "";
    const space = spaceLabel(conv.persona, conv.provider);
    const prov = PROVIDER_LABEL[conv.provider] || conv.provider;

    if (!state.activeJobs.length) {
      if (state.activePreview.length) {
        for (const t of state.activePreview) {
          const box = document.createElement("div");
          box.className = "preview-card";
          box.innerHTML = `<div class="prompt-meta"><span>${escapeHtml(t.role === "user" ? "Tú" : prov)}</span><span>Contexto reciente</span></div><div class="answer-body">${renderMarkdown(t.text)}</div>`;
          scroll.appendChild(box);
        }
      } else {
        scroll.innerHTML = `<div class="thread-empty"><h2>${escapeHtml(conv.title)}</h2><p>${escapeHtml(space)} · ${escapeHtml(prov)} — pulsa <kbd>Alt Space</kbd> o escribe abajo</p></div>`;
      }
      return;
    }

    for (const job of [...state.activeJobs].reverse()) {
      const block = document.createElement("article");
      block.className = "turn-block";
      const pending = job.status === "queued" || job.status === "running";
      const statusLabel = pending && job.progress ? job.progress
        : job.status === "completed" ? "Completado"
        : job.status === "running" ? "En curso"
        : job.status === "queued" ? "En cola"
        : job.status === "interrupted" ? "Interrumpido" : "Error";

      const receiptParts = [
        job.provider ? (PROVIDER_LABEL[job.provider] || job.provider) : null,
        job.model,
        job.effort,
        job.duration_ms ? `${(job.duration_ms / 1000).toFixed(1)} s` : null,
        typeof job.usage === "number" ? `${job.usage.toLocaleString("es-ES")} tok` : null,
      ].filter(Boolean);

      block.innerHTML = `
        <div class="user-prompt">
          <div class="prompt-meta"><span>Tú</span><span>${escapeHtml(space)}</span></div>
          <div class="prompt-text">${escapeHtml(job.text)}</div>
        </div>
        <div class="turn-status ${escapeHtml(job.status)}">
          <span>${escapeHtml(statusLabel)}</span>
          ${pending ? `<button class="ghost-btn compact cancel-job-btn" type="button">Cancelar</button>` : ""}
        </div>
        ${job.answer ? `<div class="answer-body">${renderMarkdown(job.answer)}</div>` : ""}
        ${job.error ? `<div class="turn-error">${escapeHtml(job.error)}</div>` : ""}
        <div class="turn-footer">
          <div class="turn-actions">
            ${job.answer ? `<button class="ghost-btn compact listen-btn" type="button">Escuchar</button><button class="ghost-btn compact copy-btn" type="button">Copiar</button><span class="export-sep">|</span><button class="ghost-btn compact exp-btn" data-fmt="pdf" type="button">PDF</button><button class="ghost-btn compact exp-btn" data-fmt="docx" type="button">Word</button><button class="ghost-btn compact exp-btn" data-fmt="xlsx" type="button">Excel</button><button class="ghost-btn compact exp-btn" data-fmt="pptx" type="button">PPT</button>` : ""}
          </div>
          <span class="receipt-line tabular">${escapeHtml(receiptParts.join(" · "))}</span>
        </div>
      `;
      block.querySelector(".cancel-job-btn")?.addEventListener("click", () => {
        api(`/v1/jobs/${job.id}/cancel`, { method: "POST" }).then(() => loadThread(conv.id, { silent: true }));
      });
      block.querySelector(".listen-btn")?.addEventListener("click", () => speakText(job.answer, conv.persona));
      const copyBtn = block.querySelector(".copy-btn");
      copyBtn?.addEventListener("click", () => {
        navigator.clipboard?.writeText(job.answer || "");
        copyBtn.textContent = "Copiado";
        setTimeout(() => { copyBtn.textContent = "Copiar"; }, 1400);
      });
      block.querySelectorAll(".exp-btn").forEach((btn) => {
        btn.addEventListener("click", () => exportAnswer(btn.dataset.fmt, conv.title, job.answer));
      });
      scroll.appendChild(block);
    }
    scroll.scrollTop = scroll.scrollHeight;
  }

  async function submitToThread(convId, persona, text, { profile, attachment } = {}) {
    const body = { id: uuidv4(), persona: persona || "jarvis", text, fast: false, conversation: convId };
    if (profile) body.profile = profile;
    if (attachment) body.attachment = attachment;
    await api("/v1/jobs", { method: "POST", body });
    await loadThread(convId, { silent: true });
  }

  async function handleSend(text) {
    const clean = (text || "").trim();
    const attach = state.pendingAttachment;
    if (!clean && !attach) return;
    $("sendBtn").disabled = true;
    renderVisorChoices([]);
    try {
      const selectedProfile = $("localProfileSelect")?.value || "smart";
      if (attach) {
        const promptText = clean || `Analiza el archivo adjunto ${attach.name}`;
        setPendingAttachment(null);
        const active = state.conversations.find((c) => c.id === state.activeId);
        let targetId = active?.provider === "local" ? active.id : null;
        if (!targetId) {
          const created = await api("/v1/conversations", {
            method: "POST",
            body: { id: uuidv4(), persona: "jarvis", provider: "local", model: "auto", title: `${attach.name}: ${promptText.slice(0, 50)}` },
          });
          await syncAll();
          await openThread(created.id);
          targetId = created.id;
        }
        await submitToThread(targetId, "jarvis", promptText, { profile: selectedProfile, attachment: attach.id });
        return;
      }

      if ($("fastModeCheck").checked) {
        const active = state.conversations.find((c) => c.id === state.activeId);
        const persona = active?.persona || "jarvis";
        const reply = await api("/v1/fast/chat", { method: "POST", body: { text: clean, persona, language: "es" } });
        setVoiceStatus("M.A.T.T.", reply.text, "Capa 1 · 0 cuota · 0 VRAM");
        showNotice(`Capa 1 (${reply.latency_ms} ms · 0 VRAM): ${reply.text}`, false, 14000);
        speakText(reply.text, persona);
        return;
      }

      const body = {
        text: clean,
        language: "es",
        speak: true,
        createInRepo: state.repositories.length > 0,
        voiceControls: true,
      };
      if (state.activeId) body.focus = state.activeId;
      const plan = await api("/v1/orchestrate", { method: "POST", body });
      if (plan.route_label) setRoutePill(plan.route_label);

      if (plan.action === "fast_answer" || plan.action === "system_action") {
        const msg = plan.answer || plan.prompt || "Listo, Tony.";
        setVoiceStatus("M.A.T.T.", msg, plan.route_label);
        if (state.activeId) showNotice(`${plan.route_label || "M.A.T.T."}: ${msg}`, false, 12000);
        if (plan.ui_action) openDrawer(plan.ui_action);
        if (plan.systemAction === "export_document" && plan.export?.name) {
          const url = await invoke("gateway_export_url", { name: plan.export.name });
          if (url && TAURI?.opener?.openUrl) await TAURI.opener.openUrl(url);
        }
        if (["vram_mode", "vram_unload", "memory_saved", "memory_deleted"].includes(plan.systemAction)) await syncAll();
        speakText(msg, "jarvis");
        return;
      }

      if (plan.action === "local_studio") {
        const created = await api("/v1/conversations", {
          method: "POST",
          body: {
            id: uuidv4(),
            persona: "jarvis",
            provider: "local",
            model: plan.local_mode || "auto",
            title: plan.title || clean.slice(0, 80),
          },
        });
        await syncAll();
        await openThread(created.id);
        await submitToThread(created.id, "jarvis", plan.instruction || clean, { profile: plan.local_profile || selectedProfile });
        if (plan.ui_action) openDrawer(plan.ui_action);
        if (plan.prompt) speakText(plan.prompt, "jarvis");
        return;
      }

      if (plan.action === "new" && plan.persona) {
        const created = await api("/v1/conversations", {
          method: "POST",
          body: {
            id: uuidv4(),
            persona: plan.persona,
            provider: plan.provider || "openai",
            title: plan.title || clean.slice(0, 80),
            ...(plan.repository ? { repository: plan.repository } : {}),
            ...(plan.model ? { model: plan.model } : {}),
            ...(plan.effort ? { effort: plan.effort } : {}),
          },
        });
        await syncAll();
        await openThread(created.id);
        if (plan.instruction && !plan.openOnly) await submitToThread(created.id, plan.persona, plan.instruction);
        else if (plan.prompt) speakText(plan.prompt, plan.persona);
        if (plan.ui_action) openDrawer(plan.ui_action);
      } else if (plan.conversation?.id) {
        await openThread(plan.conversation.id);
        if (plan.ui_action) openDrawer(plan.ui_action);
        if (plan.instruction && plan.action === "resume") {
          const isLocal = plan.conversation.provider === "local";
          await submitToThread(
            plan.conversation.id,
            plan.conversation.persona || "jarvis",
            plan.instruction,
            isLocal ? { profile: selectedProfile } : {},
          );
        } else if (plan.prompt) {
          speakText(plan.prompt, plan.conversation.persona || "jarvis");
        }
      } else {
        if (plan.ui_action) openDrawer(plan.ui_action);
        if (Array.isArray(plan.choices) && plan.choices.length) renderVisorChoices(plan.choices, plan.instruction || null);
        if (plan.prompt) {
          setVoiceStatus("M.A.T.T.", plan.prompt, plan.route_label);
          speakText(plan.prompt, "jarvis");
        }
      }
    } catch (err) {
      showNotice(String(err), true, 8000);
    } finally {
      $("sendBtn").disabled = false;
    }
  }

  /* ---- Inspector Drawer ---- */
  async function renderDrawer() {
    const body = $("drawerBody");
    if (state.drawerTab === "system") renderSystemTab(body);
    else if (state.drawerTab === "diff") {
      if (!state.activeId) {
        body.innerHTML = `<section class="drawer-section"><h3 class="section-title">Git Diff</h3><p class="muted-copy">Abre una conversación de BuildApp, Trading o RaS para ver los cambios del repositorio.</p></section>`;
        return;
      }
      await loadGitDiff(state.activeId);
    } else if (state.drawerTab === "studio") renderStudioTab(body);
    else if (state.drawerTab === "thread2") renderSecondThread(body);
  }

  function renderSystemTab(body) {
    const vram = state.system?.vram || {};
    const gpu = vram.gpu;
    const capa1 = state.system?.local_fast || {};
    const caps = state.system?.capabilities || {};
    const labels = { codex: "Codex", claude: "Claude", gemini: "Antigravity" };

    const quotaRows = state.quotas.length ? state.quotas.map((q) => {
      const wins = q.windows || [];
      const minRem = wins.length ? Math.min(...wins.map((w) => Number(w.remaining ?? 0))) : 0;
      const cls = !wins.length ? "" : minRem <= 20 ? "low" : minRem <= 40 ? "warn" : "";
      const summary = wins.length ? wins.map((w) => `${w.label === "WEEK" ? "Sem" : "5h"} ${Math.round(w.remaining)}%`).join(" · ") : "Sin lectura";
      return `<div class="quota-row"><div class="quota-row-top"><span class="quota-provider">${escapeHtml(labels[q.provider] || q.provider)}</span><span class="quota-nums tabular ${cls}">${escapeHtml(summary)}</span></div><progress class="hud-progress ${cls}" max="100" value="${Math.max(0, Math.min(100, minRem))}"></progress></div>`;
    }).join("") : `<p class="muted-copy">Sin lecturas recientes.</p>`;

    const usedPct = gpu && gpu.total_mb > 0 ? Math.round((gpu.used_mb / gpu.total_mb) * 100) : 0;
    const gpuLabel = gpu ? `${(gpu.used_mb / 1024).toFixed(1)} / ${(gpu.total_mb / 1024).toFixed(0)} GB` : "Solo CPU";
    const curMode = vram.mode || "sierra_safe";
    const modeDesc = {
      sierra_safe: "Reserva 4 GB libres para Sierra Chart y varias pantallas; Capa 1 a 0 VRAM.",
      balanced_gpu: "Whisper Turbo en CUDA cuando hay margen libre y voz Kokoro a 0 VRAM.",
      studio_max: "Máxima fidelidad de voz en GPU con descarga coordinada al lanzar tareas locales.",
    }[curMode] || "";

    body.innerHTML = `
      <section class="drawer-section">
        <div class="section-head"><h3 class="section-title">Cuotas incluidas</h3><button class="ghost-btn compact" id="drawerRefreshSysBtn" type="button">Actualizar</button></div>
        ${quotaRows}
      </section>
      <section class="drawer-section">
        <div class="section-head"><h3 class="section-title">${escapeHtml(gpu ? gpu.name.replace("NVIDIA GeForce ", "") : "GPU y VRAM")}</h3><span class="section-meta tabular">${escapeHtml(gpuLabel)}</span></div>
        ${gpu ? `<progress class="hud-progress ${usedPct >= 82 ? "warn" : ""}" max="100" value="${usedPct}"></progress>` : ""}
        <div class="segmented-control" role="radiogroup" aria-label="Política de VRAM">
          <button class="seg-btn ${curMode === "sierra_safe" ? "active" : ""}" data-vram="sierra_safe" type="button">Sierra-safe</button>
          <button class="seg-btn ${curMode === "balanced_gpu" ? "active" : ""}" data-vram="balanced_gpu" type="button">Balanced</button>
          <button class="seg-btn ${curMode === "studio_max" ? "active" : ""}" data-vram="studio_max" type="button">Studio Max</button>
        </div>
        <p class="muted-copy">${escapeHtml(modeDesc)}</p>
        <div class="drawer-actions"><button class="ghost-btn compact" id="drawerUnloadVramBtn" type="button">Liberar VRAM (0 MiB)</button></div>
      </section>
      <section class="drawer-section">
        <h3 class="section-title">Motores locales</h3>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-label">Capa 1 rápida</span><span class="kv-val">${capa1.available ? (capa1.warm ? "Caliente · 0 VRAM" : "Lista · 0 VRAM") : "Determinista"}</span></div>
          <div class="kv-row"><span class="kv-label">Antigravity ACP</span><span class="kv-val">${caps.antigravity_acp ? "Activo" : "No disponible"}</span></div>
          <div class="kv-row"><span class="kv-label">Trading</span><span class="kv-val">Solo lectura (sandbox)</span></div>
        </div>
      </section>
      <section class="drawer-section">
        <div class="section-head"><h3 class="section-title">Memoria persistente</h3><span class="section-meta tabular">${state.memory.length}</span></div>
        <form class="mem-form" id="drawerMemForm">
          <input type="text" id="drawerMemInput" class="mem-input" maxlength="400" placeholder="Ej. Prefiero respuestas breves en español">
          <button class="ghost-btn compact" type="submit">Guardar</button>
        </form>
        ${state.memory.length ? `<div class="mem-list">${state.memory.slice(0, 8).map((n) => `<div class="mem-row"><span>${escapeHtml(n.body)}</span><button class="mem-del" data-mem-del="${n.id}" type="button" aria-label="Borrar recuerdo">×</button></div>`).join("")}</div>` : `<p class="muted-copy">Sin recuerdos guardados. También puedes decir «recuerda que…».</p>`}
      </section>
      <section class="drawer-section">
        <div class="section-head">
          <h3 class="section-title">Incidentes</h3>
          <div class="drawer-actions">
            <button class="ghost-btn compact" id="copyIncidentReportBtn" type="button">Copiar informe</button>
            ${state.incidents.length ? `<button class="ghost-btn compact" id="clearIncidentsBtn" type="button">Limpiar</button>` : ""}
          </div>
        </div>
        ${state.incidents.length ? `<div class="incident-list">${state.incidents.slice(0, 6).map((inc) => `<div class="incident-row"><div class="incident-head"><span>${escapeHtml(inc.component)} · ${escapeHtml(inc.code)}</span><span>${escapeHtml(inc.id)}</span></div><div class="incident-detail">${escapeHtml(inc.detail)}</div></div>`).join("")}</div>` : `<p class="muted-copy">Sin incidentes recientes.</p>`}
      </section>
    `;
    $("drawerRefreshSysBtn")?.addEventListener("click", () => syncAll());
    $("drawerUnloadVramBtn")?.addEventListener("click", () => unloadVram());
    body.querySelectorAll("[data-vram]").forEach((btn) => btn.addEventListener("click", () => setVramMode(btn.dataset.vram)));
    $("drawerMemForm")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const val = $("drawerMemInput")?.value?.trim();
      if (!val) return;
      try {
        await api("/v1/memory", { method: "POST", body: { body: val, scope: "" } });
        await syncAll();
      } catch (err) { showNotice(String(err), true); }
    });
    body.querySelectorAll("[data-mem-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api("/v1/memory/delete", { method: "POST", body: { id: Number(btn.dataset.memDel) } });
          await syncAll();
        } catch (err) { showNotice(String(err), true); }
      });
    });
    $("copyIncidentReportBtn")?.addEventListener("click", () => {
      navigator.clipboard?.writeText(state.incidentReport || "M.A.T.T. — 0 incidentes.");
      showNotice("Informe de diagnóstico saneado copiado al portapapeles.", false, 3500);
    });
    $("clearIncidentsBtn")?.addEventListener("click", async () => {
      await api("/v1/incidents/clear", { method: "POST", body: {} });
      await syncAll();
    });
  }

  async function loadGitDiff(convId) {
    const body = $("drawerBody");
    body.innerHTML = `<section class="drawer-section"><h3 class="section-title">Cargando Git Diff…</h3></section>`;
    try {
      const data = await api(`/v1/conversations/${convId}/diff`);
      if (!data.ok) {
        body.innerHTML = `<section class="drawer-section"><h3 class="section-title">Git Diff</h3><p class="warn-copy">${escapeHtml(data.error || "No disponible")}</p></section>`;
        return;
      }
      if (!data.is_git) {
        body.innerHTML = `<section class="drawer-section"><h3 class="section-title">${escapeHtml(data.cwd || "Espacio")}</h3><p class="muted-copy">Este espacio no es un repositorio Git.</p></section>`;
        return;
      }
      const lines = (data.diff || "").split("\n").map((line) => {
        const cls = line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "del" : line.startsWith("@@") ? "hunk" : "";
        return `<span class="diff-line ${cls}">${escapeHtml(line)}</span>`;
      }).join("");
      body.innerHTML = `
        <section class="drawer-section">
          <div class="section-head"><h3 class="section-title">${escapeHtml(data.cwd)} · <span>${escapeHtml(data.branch || "")}</span></h3><button class="ghost-btn compact" id="reloadDiffBtn" type="button">Actualizar</button></div>
          <pre class="diff-pre">${escapeHtml(data.status || "Árbol limpio.")}</pre>
        </section>
        ${data.diff ? `<section class="drawer-section"><h3 class="section-title">Cambios</h3><pre class="diff-pre">${lines}</pre></section>` : ""}
      `;
      $("reloadDiffBtn")?.addEventListener("click", () => loadGitDiff(convId));
    } catch (err) {
      body.innerHTML = `<section class="drawer-section"><h3 class="section-title">Git Diff</h3><p class="danger-copy">${escapeHtml(String(err))}</p></section>`;
    }
  }

  function renderStudioTab(body) {
    const lb = state.system?.local_bridge || {};
    const media = state.system?.recent_media || [];
    const models = Object.values(lb.models || {});
    const ds = lb.deepseek;
    body.innerHTML = `
      <section class="drawer-section">
        <div class="section-head"><h3 class="section-title">Estudio local y Hermes</h3><span class="section-meta ${lb.available ? "live" : ""}">${lb.available ? (lb.hermes ? "Hermes activo" : "En línea") : "Sin conexión"}</span></div>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-label">Modelos listos</span><span class="kv-val tabular">${lb.ready_count || 0} / ${lb.total_count || 0}</span></div>
          <div class="kv-row"><span class="kv-label">Estado GPU local</span><span class="kv-val">${lb.busy ? "Ocupada" : "Libre"}</span></div>
        </div>
        ${ds ? `<div class="quota-row"><div class="quota-row-top"><span class="quota-provider">DeepSeek 4.1</span><span class="quota-nums tabular">${ds.done_gb} / ${Math.round(ds.total_gb)} GB · ${ds.progress_pct}%</span></div><progress class="hud-progress" max="100" value="${Number(ds.progress_pct) || 0}"></progress></div>` : ""}
        <div class="drawer-actions"><button class="primary-btn" id="launchHermesBtn" type="button">Nuevo chat local</button><button class="ghost-btn compact" id="launchHyperBtn" type="button">HyperFrames</button></div>
      </section>
      ${models.length ? `<section class="drawer-section"><div class="section-head"><h3 class="section-title">Especialistas</h3><span class="section-meta tabular">${models.length}</span></div><div class="model-grid">${models.map((m) => `<div class="model-tile"><span class="model-key">${escapeHtml(m.key)}</span><span class="model-name">${escapeHtml(m.name)}</span><span class="model-state">${m.ready ? "Listo" : escapeHtml(m.state || "Pendiente")}</span></div>`).join("")}</div></section>` : ""}
      ${media.length ? `<section class="drawer-section"><h3 class="section-title">Resultados recientes</h3><div class="media-list">${media.map((f) => `<button type="button" class="media-link" data-media="${escapeHtml(f.name)}"><strong>${escapeHtml(f.name)}</strong><span class="tabular">${(f.size_bytes / 1024).toFixed(0)} KB</span></button>`).join("")}</div></section>` : ""}
    `;
    $("launchHermesBtn")?.addEventListener("click", () => openNewModal("local", "auto"));
    $("launchHyperBtn")?.addEventListener("click", () => openNewModal("local", "hyperframes"));
    body.querySelectorAll("[data-media]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const url = await invoke("gateway_file_url", { name: btn.dataset.media });
          if (TAURI?.opener?.openUrl) await TAURI.opener.openUrl(url);
        } catch (err) {
          showNotice(String(err), true);
        }
      });
    });
  }

  async function loadSecondThread(id) {
    state.secondId = id;
    try {
      const payload = await api(`/v1/conversations/${id}`);
      state.secondJobs = payload.jobs || [];
      if (state.drawerOpen && state.drawerTab === "thread2") renderSecondThread($("drawerBody"));
    } catch (_) {}
  }

  function renderSecondThread(body) {
    const options = state.conversations.map((c) => `<option value="${c.id}" ${c.id === state.secondId ? "selected" : ""}>${escapeHtml(c.title)} (${escapeHtml(spaceLabel(c.persona, c.provider))})</option>`).join("");
    const turns = [...state.secondJobs].reverse().slice(-6).map((j) => `<section class="drawer-section"><div class="section-head"><span class="section-meta">${escapeHtml(j.status)}</span><span class="section-meta">${escapeHtml(j.model || "")}</span></div><div class="second-prompt">${escapeHtml(j.text)}</div>${j.answer ? `<div class="answer-body">${renderMarkdown(j.answer)}</div>` : ""}</section>`).join("");
    body.innerHTML = `<section class="drawer-section"><h3 class="section-title">Hilo paralelo</h3><select id="secondThreadSelect" class="drawer-select" aria-label="Elegir segundo hilo"><option value="">Elige una conversación…</option>${options}</select></section>${turns || '<section class="drawer-section"><p class="muted-copy">Sigue un segundo hilo en directo.</p></section>'}`;
    $("secondThreadSelect")?.addEventListener("change", (ev) => { if (ev.target.value) loadSecondThread(ev.target.value); });
  }

  /* ---- Optical Core Canvas ---- */
  function drawCore(ts) {
    const canvas = $("visorCanvas");
    if (canvas && !$("visorHome").classList.contains("hidden")) {
      const ctx = canvas.getContext("2d");
      const w = canvas.width;
      const h = canvas.height;
      const cx = w / 2;
      const cy = h / 2;
      const maxR = w * 0.42;
      const t = (ts || 0) / 1000;
      ctx.clearRect(0, 0, w, h);

      const active = state.listening || state.speaking;
      const energy = REDUCE_MOTION ? 0
        : state.listening ? Math.max(0.18, state.audioEnergy)
        : state.speaking ? (0.30 + 0.32 * Math.abs(Math.sin(t * 5.2)))
        : 0;

      const ambient = ctx.createRadialGradient(cx, cy, maxR * 0.12, cx, cy, maxR * 0.96);
      ambient.addColorStop(0, `rgba(103, 227, 244, ${active ? 0.16 : 0.08})`);
      ambient.addColorStop(0.55, `rgba(103, 227, 244, ${active ? 0.05 : 0.02})`);
      ambient.addColorStop(1, "rgba(103, 227, 244, 0)");
      ctx.fillStyle = ambient;
      ctx.beginPath();
      ctx.arc(cx, cy, maxR * 0.96, 0, Math.PI * 2);
      ctx.fill();

      for (let i = 0; i < 72; i++) {
        const a = (i / 72) * Math.PI * 2 - Math.PI / 2;
        const cardinal = i % 18 === 0;
        const major = i % 6 === 0;
        const r1 = maxR * (cardinal ? 0.80 : major ? 0.84 : 0.87);
        const r2 = maxR * (cardinal ? 0.92 : 0.90);
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
        ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
        ctx.strokeStyle = cardinal ? `rgba(103, 227, 244, ${0.65 + energy * 0.35})` : major ? `rgba(103, 227, 244, ${0.34 + energy * 0.35})` : `rgba(206, 232, 248, ${0.12 + energy * 0.16})`;
        ctx.lineWidth = cardinal ? 2.6 : 1.5;
        ctx.stroke();
      }
      ctx.font = "500 16px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.fillStyle = `rgba(125, 198, 214, ${0.42 + energy * 0.35})`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (const [label, dx, dy] of [["000", 0, -maxR * 0.99], ["090", maxR * 1.01, 0], ["180", 0, maxR * 0.99], ["270", -maxR * 1.01, 0]]) ctx.fillText(label, cx + dx, cy + dy);

      const drift = REDUCE_MOTION ? 0 : t * (active ? 0.45 : 0.10);
      const drawArcSet = (radius, segs, gap, phase, width, alpha) => {
        const span = (Math.PI * 2) / segs;
        ctx.strokeStyle = `rgba(103, 227, 244, ${alpha})`;
        ctx.lineWidth = width;
        for (let s = 0; s < segs; s++) {
          ctx.beginPath();
          ctx.arc(cx, cy, radius, phase + s * span + gap / 2, phase + (s + 1) * span - gap / 2);
          ctx.stroke();
        }
      };
      drawArcSet(maxR * 0.74, 3, 0.44, drift, 2.8, 0.42 + energy * 0.42);
      drawArcSet(maxR * 0.60, 4, 0.36, -drift * 1.35 + 0.4, 2.0, 0.28 + energy * 0.38);

      const waveR = maxR * 0.67;
      const drawWaveArc = (centerAngle, spread) => {
        const steps = 44;
        for (let ribbon = 0; ribbon < 2; ribbon++) {
          ctx.beginPath();
          for (let i = 0; i <= steps; i++) {
            const u = i / steps;
            const centered = Math.abs(u - 0.5) * 2;
            const envelope = Math.cos(centered * Math.PI * 0.5);
            const sampleIdx = Math.min(state.waveSamples.length - 1, Math.floor(centered * 18));
            const liveAmp = state.listening ? state.waveSamples[sampleIdx] : energy;
            const idleRipple = active ? 0 : (ribbon === 0 ? 2.5 : 1.5) * Math.sin(u * Math.PI * 4 - t * 1.4);
            const harmonic = Math.sin(u * Math.PI * (ribbon === 0 ? 6 : 9) - t * (ribbon === 0 ? 8 : -6));
            const disp = idleRipple + (ribbon === 0 ? 24 : 14) * liveAmp * envelope * harmonic;
            const ang = centerAngle - spread / 2 + u * spread;
            const rr = waveR + disp;
            const x = cx + Math.cos(ang) * rr;
            const y = cy + Math.sin(ang) * rr;
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
          }
          ctx.strokeStyle = ribbon === 0 ? `rgba(103, 227, 244, ${active ? 0.92 : 0.48})` : `rgba(186, 244, 254, ${active ? 0.54 : 0.22})`;
          ctx.lineWidth = ribbon === 0 ? 2.8 : 1.5;
          ctx.lineCap = "round";
          ctx.stroke();
        }
      };
      drawWaveArc(-Math.PI / 2, Math.PI * 0.68);
      drawWaveArc(Math.PI / 2, Math.PI * 0.68);

      ctx.beginPath();
      ctx.arc(cx, cy, maxR * 0.44, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(103, 227, 244, ${0.32 + energy * 0.48})`;
      ctx.lineWidth = 1.8;
      ctx.stroke();
    }
    if (!REDUCE_MOTION) requestAnimationFrame(drawCore);
  }

  function openNewModal(defaultProvider = "openai", defaultLocalMode = "auto") {
    $("newProvider").value = defaultProvider;
    $("newLocalMode").value = defaultLocalMode;
    $("newLocalModeWrap").classList.toggle("hidden", defaultProvider !== "local");
    $("newTitle").value = "";
    $("newModal").classList.remove("hidden");
    $("newTitle").focus();
  }

  function openPalette() {
    $("paletteModal").classList.remove("hidden");
    $("paletteInput").value = "";
    renderPalette("");
    $("paletteInput").focus();
  }

  function renderPalette(query) {
    const q = query.trim().toLowerCase();
    const actions = [
      { label: "Volver al visor principal de M.A.T.T.", tag: "visor", run: () => showVisorHome() },
      { label: "Nueva conversación en Antigravity (agy acp)", tag: "acción", run: () => openNewModal("gemini") },
      { label: "Nueva conversación en Local y Hermes (0 cuota)", tag: "acción", run: () => openNewModal("local", "auto") },
      { label: "Abrir panel de Sistema, cuotas y VRAM", tag: "panel", run: () => openDrawer("system") },
      { label: "Abrir Git Diff del hilo actual", tag: "panel", run: () => openDrawer("diff") },
      { label: "Abrir Estudio local y Hermes", tag: "panel", run: () => openDrawer("studio") },
      { label: "Cambiar política VRAM → Sierra-safe", tag: "vram", run: () => setVramMode("sierra_safe") },
      { label: "Cambiar política VRAM → Balanced", tag: "vram", run: () => setVramMode("balanced_gpu") },
      { label: "Liberar VRAM ahora (0 MiB)", tag: "vram", run: () => unloadVram() },
      ...state.conversations.map((c) => ({
        label: c.title,
        tag: `${spaceLabel(c.persona, c.provider)} · ${PROVIDER_LABEL[c.provider] || c.provider}`,
        run: () => openThread(c.id),
      })),
    ].filter((a) => !q || a.label.toLowerCase().includes(q) || a.tag.toLowerCase().includes(q));

    const list = $("paletteList");
    list.innerHTML = "";
    for (const item of actions.slice(0, 14)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "palette-item";
      btn.innerHTML = `<span>${escapeHtml(item.label)}</span><small>${escapeHtml(item.tag)}</small>`;
      btn.addEventListener("click", () => { $("paletteModal").classList.add("hidden"); item.run(); });
      list.appendChild(btn);
    }
  }

  async function setVramMode(mode) {
    try {
      const res = await api("/v1/vram/mode", { method: "POST", body: { mode } });
      showNotice(`Política VRAM cambiada a ${res.mode}.`, false, 3500);
      await syncAll();
    } catch (err) {
      showNotice(String(err), true);
    }
  }

  async function unloadVram() {
    try {
      const res = await api("/v1/voice/unload", { method: "POST" });
      showNotice(`Liberado: ${(res.unloaded || []).join(", ") || "ya en reposo"} (0 MiB VRAM).`, false, 3500);
      await syncAll();
    } catch (err) {
      showNotice(String(err), true);
    }
  }

  function wireTauriEvents() {
    listen("matt-conn", ({ payload }) => {
      setConnection(Boolean(payload?.online));
      if (payload?.online) syncAll();
    });
    listen("matt-sse", ({ payload }) => {
      const ev = payload?.event;
      const data = payload?.data || {};
      if (ev === "job") {
        const row = state.conversations.find((c) => c.id === data.conversation);
        if (row) {
          row.status = data.status;
          if (data.progress) row.progress = data.progress;
          renderThreadList();
        }
        if (data.conversation && data.conversation === state.activeId) loadThread(state.activeId, { silent: true });
        if (data.conversation && data.conversation === state.secondId && state.drawerOpen && state.drawerTab === "thread2") loadSecondThread(state.secondId);
      } else if (ev === "catalog" || ev === "system") {
        syncAll();
      }
    });
    listen("matt-open-thread", ({ payload }) => {
      if (payload?.id) {
        syncAll().then(() => openThread(payload.id));
      }
    });
    listen("matt-ui-action", ({ payload }) => {
      if (payload?.drawer) openDrawer(payload.drawer);
      if (payload?.sync) syncAll();
    });
    listen("hud-audio", ({ payload }) => {
      const energy = Number(payload?.energy || 0);
      const phase = payload?.phase || "idle";
      state.audioEnergy = energy;
      state.listening = phase !== "idle";
      $("homeMicBtn").classList.toggle("listening", state.listening);
      $("dockMicBtn").classList.toggle("listening", state.listening);
      for (let i = state.waveSamples.length - 1; i > 0; i--) state.waveSamples[i] = state.waveSamples[i - 1] * 0.92;
      state.waveSamples[0] = energy;
      if (phase === "pausing") setVoiceStatus("Finalizando", "Enviando al detectar pausa…");
      else if (phase === "speaking") setVoiceStatus("Escuchando", "Te escucho…");
    });
    listen("hud-speaking", ({ payload }) => {
      state.speaking = Boolean(payload);
      if (!state.speaking && !state.listening) setVoiceStatus("M.A.T.T. en línea");
    });
    listen("hud-state", ({ payload }) => {
      const st = payload?.state || "idle";
      const cap = payload?.caption;
      const routeLabel = payload?.route_label;
      const map = { listening: "Escuchando", transcribing: "Transcribiendo", routing: "Enrutando", speaking: "M.A.T.T.", error: "Aviso", idle: "M.A.T.T. en línea" };
      setVoiceStatus(map[st] || "M.A.T.T. en línea", cap, routeLabel);
      if (Array.isArray(payload?.choices) && payload.choices.length && !state.activeId) renderVisorChoices(payload.choices, null);
    });
  }

  function wireUI() {
    $("winMinBtn").addEventListener("click", () => currentWin()?.minimize());
    $("winMaxBtn").addEventListener("click", () => currentWin()?.toggleMaximize());
    $("winCloseBtn").addEventListener("click", () => invoke("hide_cockpit_to_tray"));

    $("sidebarToggleBtn").addEventListener("click", () => { state.sidebarCollapsed = !state.sidebarCollapsed; applySidebarState(); });
    $("brandBtn").addEventListener("click", showVisorHome);
    $("paletteBtn").addEventListener("click", openPalette);
    $("telemetryBtn").addEventListener("click", () => (state.drawerOpen && state.drawerTab === "system" ? closeDrawer() : openDrawer("system")));
    $("drawerToggleBtn").addEventListener("click", () => (state.drawerOpen ? closeDrawer() : openDrawer(state.drawerTab || "system")));
    $("drawerCloseBtn").addEventListener("click", closeDrawer);
    document.querySelectorAll(".drawer-tab").forEach((b) => b.addEventListener("click", () => openDrawer(b.dataset.tab)));

    $("homeMicBtn").addEventListener("click", () => invoke("toggle_voice_cmd", { fromCockpit: true }));
    $("dockMicBtn").addEventListener("click", () => invoke("toggle_voice_cmd", { fromCockpit: true }));
    $("quickNewAgyBtn").addEventListener("click", () => openNewModal("gemini"));
    $("quickLocalBtn").addEventListener("click", () => openDrawer("studio"));
    $("quickSystemBtn").addEventListener("click", () => openDrawer("system"));
    $("openDiffBtn").addEventListener("click", () => openDrawer("diff"));
    $("refreshBtn").addEventListener("click", syncAll);

    $("muteBtn").addEventListener("click", async () => {
      state.muted = !state.muted;
      await invoke("set_muted_cmd", { muted: state.muted });
      $("muteBtn").setAttribute("aria-pressed", state.muted ? "true" : "false");
      $("muteSvgOn").classList.toggle("hidden", state.muted);
      $("muteSvgOff").classList.toggle("hidden", !state.muted);
    });

    $("fastModeCheck").addEventListener("change", (ev) => {
      ev.target.closest(".mode-switch")?.classList.toggle("checked", ev.target.checked);
      pushActiveContext();
    });

    $("threadSearch").addEventListener("input", (ev) => { state.searchQuery = ev.target.value; renderThreadList(); });
    $("spaceNav").addEventListener("click", (ev) => {
      const btn = ev.target.closest(".space-row");
      if (!btn) return;
      state.personaFilter = btn.dataset.persona;
      document.querySelectorAll("#spaceNav .space-row").forEach((row) => {
        const active = row === btn;
        row.classList.toggle("active", active);
        if (active) row.setAttribute("aria-current", "page");
        else row.removeAttribute("aria-current");
      });
      renderThreadList();
    });

    $("composerForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const txt = $("composerInput").value;
      if (!txt.trim() && !state.pendingAttachment) return;
      $("composerInput").value = "";
      await handleSend(txt);
    });
    $("attachBtn")?.addEventListener("click", () => $("attachInput")?.click());
    $("attachInput")?.addEventListener("change", (ev) => {
      const file = ev.target.files?.[0];
      ev.target.value = "";
      if (file) uploadAttachmentFile(file);
    });
    $("attachClearBtn")?.addEventListener("click", () => setPendingAttachment(null));
    const stage = $("visorStage");
    stage?.addEventListener("dragover", (ev) => { ev.preventDefault(); stage.classList.add("drag-over"); });
    stage?.addEventListener("dragleave", (ev) => { if (ev.target === stage) stage.classList.remove("drag-over"); });
    stage?.addEventListener("drop", (ev) => {
      ev.preventDefault();
      stage.classList.remove("drag-over");
      const file = ev.dataTransfer?.files?.[0];
      if (file) uploadAttachmentFile(file);
    });
    $("composerInput").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); $("composerForm").requestSubmit(); }
    });

    $("newThreadBtn").addEventListener("click", () => openNewModal("openai"));
    $("newModalClose").addEventListener("click", () => $("newModal").classList.add("hidden"));
    $("newCancelBtn").addEventListener("click", () => $("newModal").classList.add("hidden"));
    $("newProvider").addEventListener("change", (ev) => $("newLocalModeWrap").classList.toggle("hidden", ev.target.value !== "local"));
    $("newThreadForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const provider = $("newProvider").value;
      const body = { id: uuidv4(), persona: $("newPersona").value, provider, title: $("newTitle").value.trim() };
      if (provider === "local") body.model = $("newLocalMode").value;
      try {
        const created = await api("/v1/conversations", { method: "POST", body });
        $("newModal").classList.add("hidden");
        await syncAll();
        await openThread(created.id);
      } catch (err) {
        showNotice(String(err), true);
      }
    });

    $("paletteInput").addEventListener("input", (ev) => renderPalette(ev.target.value));
    $("paletteModal").addEventListener("click", (ev) => { if (ev.target === $("paletteModal")) $("paletteModal").classList.add("hidden"); });
    $("newModal").addEventListener("click", (ev) => { if (ev.target === $("newModal")) $("newModal").classList.add("hidden"); });

    document.addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") { ev.preventDefault(); openPalette(); }
      else if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "b") { ev.preventDefault(); state.sidebarCollapsed = !state.sidebarCollapsed; applySidebarState(); }
      else if (ev.key === "Escape") {
        if (state.listening) invoke("cancel_voice_cmd");
        $("paletteModal").classList.add("hidden");
        $("newModal").classList.add("hidden");
      }
    });
  }

  wireUI();
  wireTauriEvents();
  applySidebarState();
  drawCore(0);
  syncAll();
})();
