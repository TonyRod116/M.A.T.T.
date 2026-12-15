/* M.A.T.T. Visor Desktop Client — zero deps, reactive optical HUD core, SSE sync, unified inspector */
(() => {
  "use strict";

  const TOKEN = document.querySelector('meta[name="matt-token"]')?.getAttribute("content") || "";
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
    speechGen: 0,
    speechAbort: null,
    audioPlayer: null,
    audioUrl: null,
    backchannelTimer: null,
    backchannelAbort: null,
    sse: null,
    mediaRecorderCtx: null,
  };

  const $ = (id) => document.getElementById(id);

  function spaceLabel(persona, provider) {
    if (provider === "local") return SPACE_LABEL.local;
    return SPACE_LABEL[persona] || "M.A.T.T.";
  }

  function headers(extra = {}) {
    return Object.assign({ Authorization: `Bearer ${TOKEN}` }, extra);
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      ...options,
      headers: headers(options.headers || {}),
    });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const body = await res.json();
        if (body && body.error) msg = body.error;
      } catch (_) {}
      throw new Error(msg);
    }
    const ct = res.headers.get("content-type") || "";
    return ct.includes("application/json") ? res.json() : res;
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
    return String(text || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderMarkdown(text) {
    const src = String(text || "");
    const parts = src.split(/```([\w-]*)\n?([\s\S]*?)```/g);
    let html = "";
    for (let i = 0; i < parts.length; i += 3) {
      const prose = parts[i] || "";
      if (prose.trim()) {
        const paragraphs = prose.trim().split(/\n{2,}/);
        for (const p of paragraphs) {
          let safe = escapeHtml(p);
          safe = safe.replace(/`([^`]+)`/g, "<code>$1</code>");
          safe = safe.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
          safe = safe.replace(/\[([^\]]+)\]\((\/v1\/local\/file\/[A-Za-z0-9._-]+)\)/g, (_, label, url) => {
            const href = `${url}?token=${encodeURIComponent(TOKEN)}`;
            return `<a href="${href}" target="_blank" rel="noopener">${label}</a>`;
          });
          safe = safe.replace(/\n/g, "<br>");
          html += `<p>${safe}</p>`;
        }
      }
      if (i + 2 < parts.length) {
        const code = escapeHtml(parts[i + 2] || "");
        html += `<pre><code>${code}</code></pre>`;
      }
    }
    return html || `<p>${escapeHtml(src)}</p>`;
  }

  function uuidv4() {
    if (crypto && crypto.randomUUID) return crypto.randomUUID().toLowerCase();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
      const r = (Math.random() * 16) | 0;
      const v = c === "x" ? r : (r & 0x3) | 0x8;
      return v.toString(16);
    });
  }

  /* ---- Single-voice mutex playback (prevents overlapping voices) ---- */
  function cancelPendingBackchannel() {
    if (state.backchannelTimer) {
      clearTimeout(state.backchannelTimer);
      state.backchannelTimer = null;
    }
    if (state.backchannelAbort) {
      state.backchannelAbort.abort();
      state.backchannelAbort = null;
    }
  }

  function stopSpeech() {
    state.speechGen += 1;
    cancelPendingBackchannel();
    if (state.speechAbort) {
      state.speechAbort.abort();
      state.speechAbort = null;
    }
    if (state.audioPlayer) {
      try {
        state.audioPlayer.onended = null;
        state.audioPlayer.onerror = null;
        state.audioPlayer.pause();
      } catch (_) {}
      state.audioPlayer = null;
    }
    if (state.audioUrl) {
      URL.revokeObjectURL(state.audioUrl);
      state.audioUrl = null;
    }
    state.speaking = false;
  }

  async function speakText(text, persona = "jarvis", language = "es") {
    if (state.muted || !text || !text.trim()) return;
    stopSpeech();
    const gen = state.speechGen;
    const controller = new AbortController();
    state.speechAbort = controller;
    state.speaking = true;
    setVoiceStatus("M.A.T.T. hablando", text.slice(0, 120));
    try {
      const res = await fetch("/v1/speak", {
        method: "POST",
        headers: headers({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text: text.slice(0, 600), persona, language }),
        signal: controller.signal,
      });
      if (gen !== state.speechGen || state.muted) return;
      if (!res.ok) {
        state.speaking = false;
        setVoiceStatus("M.A.T.T. en línea");
        return;
      }
      const blob = await res.blob();
      if (gen !== state.speechGen || state.muted) return;
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      state.audioUrl = url;
      state.audioPlayer = audio;
      const finish = () => {
        if (state.audioUrl === url) {
          URL.revokeObjectURL(url);
          state.audioUrl = null;
        }
        if (state.audioPlayer === audio) {
          state.audioPlayer = null;
          state.speaking = false;
          if (!state.listening) {
            setVoiceStatus("M.A.T.T. en línea");
            $("voiceOverlay").classList.add("hidden");
          }
        }
      };
      audio.onended = finish;
      audio.onerror = finish;
      if (gen !== state.speechGen || state.muted) {
        finish();
        return;
      }
      await audio.play().catch(finish);
    } catch (_) {
      if (gen === state.speechGen) {
        state.speaking = false;
        setVoiceStatus("M.A.T.T. en línea");
      }
    } finally {
      if (state.speechAbort === controller) {
        state.speechAbort = null;
      }
    }
  }

  function setVoiceStatus(headline, caption, routeLabel) {
    if (headline) {
      $("homeVoiceState").textContent = headline;
      $("overlayVoiceState").textContent = headline;
    }
    if (caption !== undefined) {
      $("homeVoiceSub").textContent = caption;
      $("overlayVoiceSub").textContent = caption;
    }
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

  /* ---- Sidebar & Drawer layout ---- */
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
      const res = await fetch("/v1/local/attach", {
        method: "POST",
        headers: headers({ "Content-Type": "application/octet-stream", "X-Filename": file.name }),
        body: file,
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setPendingAttachment(data);
      showNotice(`Adjunto listo para IA local: ${data.name}`, false, 3500);
    } catch (err) {
      showNotice(err.message, true);
    }
  }

  async function exportAnswer(format, title, content) {
    try {
      const res = await api("/v1/documents/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ format, title, content }),
      });
      if (res?.name) {
        showNotice(`Exportado a ${res.format.toUpperCase()}: ${res.name}`, false, 5000);
        window.open(`/v1/exports/${encodeURIComponent(res.name)}?token=${encodeURIComponent(TOKEN)}`, "_blank", "noopener");
      }
    } catch (err) {
      showNotice(err.message, true);
    }
  }

  function showVisorHome() {
    state.activeId = null;
    state.activeJobs = [];
    state.activePreview = [];
    renderVisorChoices([]);
    $("visorHome").classList.remove("hidden");
    $("threadView").classList.add("hidden");
    $("voiceOverlay").classList.add("hidden");
    $("topbarContext").innerHTML = "";
    setRoutePill("");
    $("composerRoute").textContent = "Enrutado automático por contexto";
    updateLocalProfileVisibility();
    renderThreadList();
  }

  /* ---- Data sync ---- */
  async function syncAll() {
    try {
      const [convData, statusData, sysData, memData, incData] = await Promise.all([
        api("/v1/conversations?include_local=1"),
        api("/v1/status"),
        api("/v1/system"),
        api("/v1/memory").catch(() => ({ notes: [] })),
        api("/v1/incidents").catch(() => ({ incidents: [], report_text: "" })),
      ]);
      state.conversations = convData.conversations || [];
      state.repositories = convData.repositories || [];
      state.quotas = statusData.quotas || [];
      state.system = sysData;
      state.memory = memData.notes || [];
      state.incidents = incData.incidents || [];
      state.incidentReport = incData.report_text || "";
      setConnection(true);
      renderTelemetry();
      renderSpaceCounts();
      renderThreadList();
      updateLocalProfileVisibility();
      if (state.activeId) {
        await loadThread(state.activeId, { silent: true });
      }
      if (state.drawerOpen) renderDrawer();
    } catch (err) {
      setConnection(false);
      showNotice(`Sin conexión con el servicio: ${err.message}`, true, 4000);
    }
  }

  function setConnection(online) {
    $("connDot").className = `status-dot ${online ? "online" : "offline"}`;
    $("connLabel").textContent = online ? "En línea" : "Sin conexión";
  }

  function connectSSE() {
    if (state.sse) state.sse.close();
    const es = new EventSource(`/v1/events?token=${encodeURIComponent(TOKEN)}`);
    state.sse = es;
    es.onopen = () => setConnection(true);
    es.onerror = () => setConnection(false);
    es.addEventListener("job", (ev) => {
      try {
        const data = JSON.parse(ev.data);
        const row = state.conversations.find((c) => c.id === data.conversation);
        if (row) {
          row.status = data.status;
          if (data.progress) row.progress = data.progress;
          renderThreadList();
        }
        if (data.conversation && data.conversation === state.activeId) {
          loadThread(state.activeId, { silent: true });
        } else if (data.status === "completed" && row) {
          showNotice(`${row.title} ha terminado.`);
          if (!state.muted) speakText(`Tony, terminó ${row.title}.`, row.persona || "jarvis");
        }
        if (data.conversation && data.conversation === state.secondId && state.drawerOpen && state.drawerTab === "thread2") {
          loadSecondThread(state.secondId);
        }
      } catch (_) {}
    });
    es.addEventListener("catalog", () => syncAll());
    es.addEventListener("system", () => syncAll());
  }

  /* ---- Telemetry & Space Counts ---- */
  function renderTelemetry() {
    const vram = state.system?.vram;
    const capa1 = state.system?.local_fast;
    const lb = state.system?.local_bridge;

    if (vram?.gpu) {
      const usedG = (vram.gpu.used_mb / 1024).toFixed(1);
      const totG = (vram.gpu.total_mb / 1024).toFixed(0);
      $("gpuReadout").textContent = `5070 Ti · ${usedG}/${totG} GB`;
    } else {
      $("gpuReadout").textContent = "CPU";
    }

    // Subtle alert dot ONLY if any quota <= 20% or GPU tight
    let worstQuota = 100;
    for (const q of state.quotas) {
      for (const w of q.windows || []) {
        worstQuota = Math.min(worstQuota, Number(w.remaining ?? 100));
      }
    }
    const dot = $("telemetryAlertDot");
    dot.className = "telemetry-dot" + (worstQuota <= 15 ? " low" : worstQuota <= 35 ? " warn" : "");

    const parts = [];
    if (capa1?.available) {
      const lat = capa1.last_latency_ms ? ` · ${capa1.last_latency_ms} ms` : "";
      parts.push(`Capa 1 ${capa1.warm ? "caliente" : "en espera"} (0 VRAM${lat})`);
    }
    if (vram?.mode) {
      const modeNames = { sierra_safe: "Sierra-safe", balanced_gpu: "Balanced", studio_max: "Studio Max" };
      parts.push(modeNames[vram.mode] || vram.mode);
    }
    if (lb?.available && lb.hermes) {
      parts.push(`Hermes ${lb.ready_count}/${lb.total_count}`);
    }
    $("homeTelemetryLine").textContent = parts.join(" · ") || "Sistema listo";
  }

  function renderSpaceCounts() {
    const counts = { all: state.conversations.length, jarvis: 0, roberto: 0, trading: 0, rato: 0, local: 0 };
    for (const row of state.conversations) {
      if (row.provider === "local") counts.local += 1;
      if (counts[row.persona] !== undefined) counts[row.persona] += 1;
    }
    document.querySelectorAll("[data-count]").forEach((el) => {
      const key = el.dataset.count;
      el.textContent = String(counts[key] ?? 0);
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
      const hay = `${row.title} ${row.project || ""} ${space} ${prov}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function renderThreadList() {
    const list = $("threadList");
    const rows = filteredConversations();
    list.innerHTML = "";
    if (!rows.length) {
      const empty = document.createElement("div");
      empty.className = "empty-list-note";
      empty.textContent = "Sin conversaciones en este filtro";
      list.appendChild(empty);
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
    renderThreadList();
    await loadThread(id);
    if (state.drawerOpen && state.drawerTab === "diff") {
      loadGitDiff(id);
    }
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
      const metaParts = [space, prov, conv.model_override, conv.effort_override].filter(Boolean);
      $("activeSubtitle").textContent = metaParts.join(" · ");
      $("topbarContext").innerHTML =
        `<span class="ctx-title">${escapeHtml(space)}</span>` +
        `<span class="ctx-sep">·</span>` +
        `<span class="ctx-provider">${escapeHtml(prov)}</span>`;
      $("composerRoute").textContent = `${space} · ${conv.title} (${prov})`;
      updateLocalProfileVisibility();

      renderMessages(conv);

      const unreadIds = state.activeJobs.filter((j) => j.status === "completed" && j.seen === 0).map((j) => j.id);
      if (unreadIds.length) {
        api("/v1/conversations/seen", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ conversation: id, jobs: unreadIds.slice(0, 25) }),
        }).catch(() => {});
      }
    } catch (err) {
      if (!silent) showNotice(err.message, true);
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
          box.innerHTML =
            `<div class="prompt-meta"><span>${escapeHtml(t.role === "user" ? "Tú" : prov)}</span><span>Contexto reciente</span></div>` +
            `<div class="answer-body">${renderMarkdown(t.text)}</div>`;
          scroll.appendChild(box);
        }
      } else {
        const empty = document.createElement("div");
        empty.className = "thread-empty";
        empty.innerHTML = `<h2>${escapeHtml(conv.title)}</h2><p>${escapeHtml(space)} · ${escapeHtml(prov)} — pulsa <kbd>Alt Space</kbd> o escribe abajo para continuar</p>`;
        scroll.appendChild(empty);
      }
      return;
    }

    const ordered = [...state.activeJobs].reverse();
    for (const job of ordered) {
      const block = document.createElement("article");
      block.className = "turn-block";
      const pending = job.status === "queued" || job.status === "running";
      const statusLabel = pending && job.progress
        ? job.progress
        : job.status === "completed" ? "Completado"
        : job.status === "running" ? "En curso"
        : job.status === "queued" ? "En cola"
        : job.status === "interrupted" ? "Interrumpido"
        : "Error";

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
          ${pending ? `<button class="ghost-btn compact cancel-job-btn" type="button" data-id="${job.id}">Cancelar</button>` : ""}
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

      const cancelBtn = block.querySelector(".cancel-job-btn");
      if (cancelBtn) {
        cancelBtn.addEventListener("click", () => {
          api(`/v1/jobs/${job.id}/cancel`, { method: "POST" }).then(() => loadThread(conv.id, { silent: true }));
        });
      }
      const listenBtn = block.querySelector(".listen-btn");
      if (listenBtn) listenBtn.addEventListener("click", () => speakText(job.answer, conv.persona));
      const copyBtn = block.querySelector(".copy-btn");
      if (copyBtn) {
        copyBtn.addEventListener("click", () => {
          navigator.clipboard?.writeText(job.answer || "");
          copyBtn.textContent = "Copiado";
          setTimeout(() => { copyBtn.textContent = "Copiar"; }, 1400);
        });
      }
      block.querySelectorAll(".exp-btn").forEach((btn) => {
        btn.addEventListener("click", () => exportAnswer(btn.dataset.fmt, conv.title, job.answer));
      });
      scroll.appendChild(block);
    }
    scroll.scrollTop = scroll.scrollHeight;
  }

  function renderVisorChoices(choices, instruction) {
    const box = $("visorChoices");
    const home = $("visorHome");
    if (!box) return;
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
      const tag = pr === sp ? sp : `${sp} · ${pr}`;
      btn.innerHTML = `<span>${i + 1}. ${escapeHtml(row.title)}</span><small>${escapeHtml(tag)}</small>`;
      btn.addEventListener("click", async () => {
        box.classList.add("hidden");
        box.innerHTML = "";
        if (home) home.classList.remove("has-choices");
        await openThread(row.id);
        if (instruction) await handleSend(instruction);
      });
      box.appendChild(btn);
    }
    box.scrollTop = 0;
    box.classList.remove("hidden");
    if (home) home.classList.add("has-choices");
  }

  function scheduleBackchannel({ text, persona, action_hint, delayMs = 0 }) {
    cancelPendingBackchannel();
    if (state.muted) return;
    const expectedGen = state.speechGen;
    const fire = () => {
      state.backchannelTimer = null;
      if (state.muted || state.speechGen !== expectedGen) return;
      const controller = new AbortController();
      state.backchannelAbort = controller;
      fetch("/v1/fast/backchannel", {
        method: "POST",
        headers: headers({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text, persona, language: "es", action_hint }),
        signal: controller.signal,
      })
        .then((res) => (res.ok ? res.json() : null))
        .then((bc) => {
          if (state.backchannelAbort === controller) state.backchannelAbort = null;
          if (bc?.text && state.speechGen === expectedGen && !state.muted) {
            speakText(bc.text, persona);
          }
        })
        .catch(() => {
          if (state.backchannelAbort === controller) state.backchannelAbort = null;
        });
    };
    if (delayMs > 0) {
      state.backchannelTimer = setTimeout(fire, delayMs);
    } else {
      fire();
    }
  }

  async function submitToThread(convId, persona, text, { profile, attachment } = {}) {
    const payload = {
      id: uuidv4(),
      persona: persona || "jarvis",
      text,
      fast: false,
      conversation: convId,
    };
    if (profile) payload.profile = profile;
    if (attachment) payload.attachment = attachment;
    await api("/v1/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    await loadThread(convId, { silent: true });
  }

  /* ---- Sending ---- */
  async function handleSend(text, { fromVoice = false } = {}) {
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
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              id: uuidv4(),
              persona: "jarvis",
              provider: "local",
              model: "auto",
              title: `${attach.name}: ${promptText.slice(0, 50)}`,
            }),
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
        const reply = await api("/v1/fast/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: clean, persona, language: "es" }),
        });
        setVoiceStatus("M.A.T.T.", reply.text, "Capa 1 · 0 cuota · 0 VRAM");
        showNotice(`Capa 1 (${reply.latency_ms} ms · 0 VRAM): ${reply.text}`, false, 14000);
        if (!state.muted) speakText(reply.text, persona);
        return;
      }

      if (fromVoice && !state.muted) {
        scheduleBackchannel({ text: clean, persona: "jarvis", action_hint: "search", delayMs: 550 });
      }
      const reqBody = {
        text: clean,
        language: "es",
        speak: true,
        createInRepo: state.repositories.length > 0,
        voiceControls: true,
      };
      if (state.activeId) reqBody.focus = state.activeId;
      const plan = await api("/v1/orchestrate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(reqBody),
      });
      cancelPendingBackchannel();
      if (plan.route_label) setRoutePill(plan.route_label);

      if (plan.action === "fast_answer" || plan.action === "system_action") {
        const msg = plan.answer || plan.prompt || "Listo, Tony.";
        setVoiceStatus("M.A.T.T.", msg, plan.route_label);
        if (state.activeId) showNotice(`${plan.route_label || "M.A.T.T."}: ${msg}`, false, 12000);
        if (plan.ui_action) openDrawer(plan.ui_action);
        if (plan.systemAction === "export_document" && plan.export?.name) {
          window.open(`/v1/exports/${encodeURIComponent(plan.export.name)}?token=${encodeURIComponent(TOKEN)}`, "_blank", "noopener");
        }
        if (["vram_mode", "vram_unload", "memory_saved", "memory_deleted"].includes(plan.systemAction)) await syncAll();
        if (!state.muted) speakText(msg, "jarvis");
        return;
      }

      if (plan.action === "local_studio") {
        const created = await api("/v1/conversations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            id: uuidv4(),
            persona: "jarvis",
            provider: "local",
            model: plan.local_mode || "auto",
            title: plan.title || clean.slice(0, 80),
          }),
        });
        await syncAll();
        await openThread(created.id);
        await submitToThread(created.id, "jarvis", plan.instruction || clean, { profile: plan.local_profile || selectedProfile });
        if (plan.ui_action) openDrawer(plan.ui_action);
        if (plan.prompt && !state.muted) speakText(plan.prompt, "jarvis");
        return;
      }

      if (plan.action === "new" && plan.persona) {
        const created = await api("/v1/conversations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            id: uuidv4(),
            persona: plan.persona,
            provider: plan.provider || "openai",
            title: plan.title || clean.slice(0, 80),
            ...(plan.repository ? { repository: plan.repository } : {}),
            ...(plan.model ? { model: plan.model } : {}),
            ...(plan.effort ? { effort: plan.effort } : {}),
          }),
        });
        await syncAll();
        await openThread(created.id);
        if (plan.instruction && !plan.openOnly) {
          await submitToThread(created.id, plan.persona, plan.instruction);
        } else if (plan.prompt && !state.muted) {
          speakText(plan.prompt, plan.persona);
        }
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
        } else if (plan.prompt && !state.muted) {
          speakText(plan.prompt, plan.conversation.persona || "jarvis");
        }
      } else {
        if (plan.ui_action) openDrawer(plan.ui_action);
        if (Array.isArray(plan.choices) && plan.choices.length) {
          renderVisorChoices(plan.choices, plan.instruction || null);
        }
        if (plan.prompt) {
          setVoiceStatus("M.A.T.T.", plan.prompt, plan.route_label);
          if (!state.muted) speakText(plan.prompt, "jarvis");
        }
      }
    } catch (err) {
      cancelPendingBackchannel();
      showNotice(err.message, true, 8000);
    } finally {
      $("sendBtn").disabled = false;
    }
  }

  /* ---- Inspector Drawer: Sistema | Diff | Estudio | Hilo 2 ---- */
  async function renderDrawer() {
    const body = $("drawerBody");
    if (state.drawerTab === "system") {
      renderSystemTab(body);
    } else if (state.drawerTab === "diff") {
      if (!state.activeId) {
        body.innerHTML = `<section class="drawer-section"><h3 class="section-title">Git Diff</h3><p class="muted-copy">Abre una conversación de BuildApp, Trading o RaS para revisar los cambios locales del repositorio.</p></section>`;
        return;
      }
      await loadGitDiff(state.activeId);
    } else if (state.drawerTab === "studio") {
      renderStudioTab(body);
    } else if (state.drawerTab === "thread2") {
      renderSecondThread(body);
    }
  }

  function renderSystemTab(body) {
    const vram = state.system?.vram || {};
    const gpu = vram.gpu;
    const capa1 = state.system?.local_fast || {};
    const caps = state.system?.capabilities || {};
    const labels = { codex: "Codex", claude: "Claude", gemini: "Antigravity" };

    const quotaRows = state.quotas.length
      ? state.quotas.map((q) => {
          const wins = q.windows || [];
          const minRem = wins.length ? Math.min(...wins.map((w) => Number(w.remaining ?? 0))) : 0;
          const cls = !wins.length ? "" : minRem <= 20 ? "low" : minRem <= 40 ? "warn" : "";
          const summary = wins.length
            ? wins.map((w) => `${w.label === "WEEK" ? "Sem" : "5h"} ${Math.round(w.remaining)}%`).join(" · ")
            : "Sin lectura";
          return `
            <div class="quota-row">
              <div class="quota-row-top">
                <span class="quota-provider">${escapeHtml(labels[q.provider] || q.provider)}</span>
                <span class="quota-nums tabular ${cls}">${escapeHtml(summary)}</span>
              </div>
              <progress class="hud-progress ${cls}" max="100" value="${Math.max(0, Math.min(100, minRem))}"></progress>
            </div>
          `;
        }).join("")
      : `<p class="muted-copy">Sin lecturas de cuota recientes.</p>`;

    const usedPct = gpu && gpu.total_mb > 0 ? Math.round((gpu.used_mb / gpu.total_mb) * 100) : 0;
    const gpuLabel = gpu
      ? `${(gpu.used_mb / 1024).toFixed(1)} / ${(gpu.total_mb / 1024).toFixed(0)} GB`
      : "Solo CPU";
    const curMode = vram.mode || "sierra_safe";
    const modeDesc = {
      sierra_safe: "Reserva 4 GB libres para Sierra Chart y varias pantallas; Capa 1 a 0 VRAM.",
      balanced_gpu: "Whisper Turbo en CUDA cuando hay margen libre y voz Kokoro a 0 VRAM.",
      studio_max: "Máxima fidelidad de voz en GPU con descarga coordinada al lanzar tareas locales.",
    }[curMode] || "Reserva margen de GPU para el resto de aplicaciones.";

    body.innerHTML = `
      <section class="drawer-section">
        <div class="section-head">
          <h3 class="section-title">Cuotas incluidas</h3>
          <button class="ghost-btn compact" id="drawerRefreshSysBtn" type="button">Actualizar</button>
        </div>
        ${quotaRows}
      </section>

      <section class="drawer-section">
        <div class="section-head">
          <h3 class="section-title">${escapeHtml(gpu ? gpu.name.replace("NVIDIA GeForce ", "") : "GPU y VRAM")}</h3>
          <span class="section-meta tabular">${escapeHtml(gpuLabel)}</span>
        </div>
        ${gpu ? `<progress class="hud-progress ${usedPct >= 82 ? "warn" : ""}" max="100" value="${usedPct}"></progress>` : ""}
        <div class="segmented-control" role="radiogroup" aria-label="Política de VRAM">
          <button class="seg-btn ${curMode === "sierra_safe" ? "active" : ""}" data-vram="sierra_safe" type="button">Sierra-safe</button>
          <button class="seg-btn ${curMode === "balanced_gpu" ? "active" : ""}" data-vram="balanced_gpu" type="button">Balanced</button>
          <button class="seg-btn ${curMode === "studio_max" ? "active" : ""}" data-vram="studio_max" type="button">Studio Max</button>
        </div>
        <p class="muted-copy">${escapeHtml(modeDesc)}</p>
        <div class="drawer-actions">
          <button class="ghost-btn compact" id="drawerUnloadVramBtn" type="button">Liberar VRAM (0 MiB)</button>
        </div>
      </section>

      <section class="drawer-section">
        <h3 class="section-title">Motores locales</h3>
        <div class="kv-list">
          <div class="kv-row">
            <span class="kv-label">Capa 1 rápida</span>
            <span class="kv-val">${capa1.available ? (capa1.warm ? "Caliente · 0 VRAM" : "Lista · 0 VRAM") : "Determinista"}</span>
          </div>
          <div class="kv-row">
            <span class="kv-label">Antigravity ACP</span>
            <span class="kv-val">${caps.antigravity_acp ? "Activo" : "No disponible"}</span>
          </div>
          <div class="kv-row">
            <span class="kv-label">Trading</span>
            <span class="kv-val">Solo lectura (sandbox)</span>
          </div>
        </div>
      </section>

      <section class="drawer-section">
        <div class="section-head">
          <h3 class="section-title">Memoria persistente</h3>
          <span class="section-meta tabular">${state.memory.length}</span>
        </div>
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
    body.querySelectorAll("[data-vram]").forEach((btn) => {
      btn.addEventListener("click", () => setVramMode(btn.dataset.vram));
    });
    $("drawerMemForm")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const val = $("drawerMemInput")?.value?.trim();
      if (!val) return;
      try {
        await api("/v1/memory", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ body: val, scope: "" }) });
        await syncAll();
      } catch (err) { showNotice(err.message, true); }
    });
    body.querySelectorAll("[data-mem-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api("/v1/memory/delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: Number(btn.dataset.memDel) }) });
          await syncAll();
        } catch (err) { showNotice(err.message, true); }
      });
    });
    $("copyIncidentReportBtn")?.addEventListener("click", () => {
      navigator.clipboard?.writeText(state.incidentReport || "M.A.T.T. — 0 incidentes.");
      showNotice("Informe de diagnóstico saneado copiado al portapapeles.", false, 3500);
    });
    $("clearIncidentsBtn")?.addEventListener("click", async () => {
      await api("/v1/incidents/clear", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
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
        const cls = line.startsWith("+") && !line.startsWith("+++") ? "add"
          : line.startsWith("-") && !line.startsWith("---") ? "del"
          : line.startsWith("@@") ? "hunk" : "";
        return `<span class="diff-line ${cls}">${escapeHtml(line)}</span>`;
      }).join("");

      body.innerHTML = `
        <section class="drawer-section">
          <div class="section-head">
            <h3 class="section-title">${escapeHtml(data.cwd)} · <span>${escapeHtml(data.branch || "")}</span></h3>
            <button class="ghost-btn compact" id="reloadDiffBtn" type="button">Actualizar</button>
          </div>
          <pre class="diff-pre">${escapeHtml(data.status || "Árbol de trabajo limpio.")}</pre>
        </section>
        ${data.diff ? `<section class="drawer-section"><h3 class="section-title">Cambios ${data.truncated ? "(recortado a 48 KB)" : ""}</h3><pre class="diff-pre">${lines}</pre></section>` : ""}
      `;
      $("reloadDiffBtn")?.addEventListener("click", () => loadGitDiff(convId));
    } catch (err) {
      body.innerHTML = `<section class="drawer-section"><h3 class="section-title">Git Diff</h3><p class="danger-copy">${escapeHtml(err.message)}</p></section>`;
    }
  }

  function renderStudioTab(body) {
    const lb = state.system?.local_bridge || {};
    const media = state.system?.recent_media || [];
    const models = Object.values(lb.models || {});
    const ds = lb.deepseek;

    body.innerHTML = `
      <section class="drawer-section">
        <div class="section-head">
          <h3 class="section-title">Estudio local y Hermes</h3>
          <span class="section-meta ${lb.available ? "live" : ""}">${lb.available ? (lb.hermes ? "Hermes activo" : "En línea") : "Sin conexión"}</span>
        </div>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-label">Modelos listos</span><span class="kv-val tabular">${lb.ready_count || 0} / ${lb.total_count || 0}</span></div>
          <div class="kv-row"><span class="kv-label">Estado GPU local</span><span class="kv-val">${lb.busy ? "Ocupada" : "Libre"}</span></div>
        </div>
        ${ds ? `
          <div class="quota-row">
            <div class="quota-row-top">
              <span class="quota-provider">DeepSeek 4.1</span>
              <span class="quota-nums tabular">${ds.done_gb} / ${Math.round(ds.total_gb)} GB · ${ds.progress_pct}%</span>
            </div>
            <progress class="hud-progress" max="100" value="${Number(ds.progress_pct) || 0}"></progress>
          </div>
        ` : ""}
        <div class="drawer-actions">
          <button class="primary-btn" id="launchHermesBtn" type="button">Nuevo chat local</button>
          <button class="ghost-btn compact" id="launchHyperBtn" type="button">HyperFrames</button>
        </div>
      </section>

      ${models.length ? `
        <section class="drawer-section">
          <div class="section-head">
            <h3 class="section-title">Especialistas</h3>
            <span class="section-meta tabular">${models.length}</span>
          </div>
          <div class="model-grid">
            ${models.map((m) => `
              <div class="model-tile">
                <span class="model-key">${escapeHtml(m.key)}</span>
                <span class="model-name">${escapeHtml(m.name)}</span>
                <span class="model-state">${m.ready ? "Listo" : escapeHtml(m.state || "Pendiente")}</span>
              </div>
            `).join("")}
          </div>
        </section>
      ` : ""}

      ${media.length ? `
        <section class="drawer-section">
          <h3 class="section-title">Resultados recientes</h3>
          <div class="media-list">
            ${media.map((f) => `
              <a class="media-link" href="/v1/local/file/${encodeURIComponent(f.name)}?token=${encodeURIComponent(TOKEN)}" target="_blank" rel="noopener">
                <strong>${escapeHtml(f.name)}</strong>
                <span class="tabular">${(f.size_bytes / 1024).toFixed(0)} KB</span>
              </a>
            `).join("")}
          </div>
        </section>
      ` : ""}
    `;
    $("launchHermesBtn")?.addEventListener("click", () => openNewModal("local", "auto"));
    $("launchHyperBtn")?.addEventListener("click", () => openNewModal("local", "hyperframes"));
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
    const options = state.conversations.map((c) =>
      `<option value="${c.id}" ${c.id === state.secondId ? "selected" : ""}>${escapeHtml(c.title)} (${escapeHtml(spaceLabel(c.persona, c.provider))})</option>`
    ).join("");
    const turns = [...state.secondJobs].reverse().slice(-6).map((j) => `
      <section class="drawer-section">
        <div class="section-head">
          <span class="section-meta">${escapeHtml(j.status)}</span>
          <span class="section-meta">${escapeHtml(j.model || "")}</span>
        </div>
        <div class="second-prompt">${escapeHtml(j.text)}</div>
        ${j.answer ? `<div class="answer-body">${renderMarkdown(j.answer)}</div>` : ""}
      </section>
    `).join("");

    body.innerHTML = `
      <section class="drawer-section">
        <h3 class="section-title">Hilo paralelo</h3>
        <select id="secondThreadSelect" class="drawer-select" aria-label="Elegir segundo hilo">
          <option value="">Elige una conversación…</option>
          ${options}
        </select>
      </section>
      ${turns || '<section class="drawer-section"><p class="muted-copy">Sigue un segundo hilo en directo sin salir de tu conversación principal.</p></section>'}
    `;
    $("secondThreadSelect")?.addEventListener("change", (ev) => {
      if (ev.target.value) loadSecondThread(ev.target.value);
    });
  }

  /* ---- Web Audio 16 kHz WAV capture + Live Mark-Visor Optical Core ---- */
  function encodeWav16k(chunks, sourceRate) {
    let total = 0;
    for (const c of chunks) total += c.length;
    const merged = new Float32Array(total);
    let offset = 0;
    for (const c of chunks) { merged.set(c, offset); offset += c.length; }
    const targetRate = 16000;
    const outLen = Math.max(1, Math.floor((merged.length * targetRate) / sourceRate));
    const buffer = new ArrayBuffer(44 + outLen * 2);
    const view = new DataView(buffer);
    const writeStr = (off, s) => { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + outLen * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, targetRate, true);
    view.setUint32(28, targetRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, outLen * 2, true);
    const ratio = sourceRate / targetRate;
    for (let i = 0; i < outLen; i++) {
      const idx = Math.min(merged.length - 1, Math.floor(i * ratio));
      const s = Math.max(-1, Math.min(1, merged[idx]));
      view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Blob([buffer], { type: "audio/wav" });
  }

  function setMicActiveUI(active) {
    $("homeMicBtn").classList.toggle("listening", active);
    $("dockMicBtn").classList.toggle("listening", active);
    $("overlayMicBtn").classList.toggle("listening", active);
  }

  async function toggleVoice() {
    if (state.listening) {
      stopVoiceAndTranscribe();
      return;
    }
    stopSpeech();
    renderVisorChoices([]);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const src = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(1024, 1, 1);
      const silentGain = ctx.createGain();
      silentGain.gain.value = 0;

      const chunks = [];
      const vad = {
        elapsedMs: 0,
        noiseFloor: 0.008,
        noiseSum: 0,
        noiseFrames: 0,
        speechStreakMs: 0,
        speechDetected: false,
        speechMs: 0,
        silenceMs: 0,
        pausingCueShown: false,
        stopping: false,
      };
      const rec = { stream, ctx, src, processor, silentGain, chunks, vad };

      processor.onaudioprocess = (ev) => {
        if (vad.stopping || state.mediaRecorderCtx !== rec) return;
        const data = ev.inputBuffer.getChannelData(0);
        chunks.push(new Float32Array(data));
        const frameMs = (data.length / ctx.sampleRate) * 1000;
        vad.elapsedMs += frameMs;

        let peak = 0;
        let sum = 0;
        for (let i = 0; i < data.length; i++) {
          const a = Math.abs(data[i]);
          if (a > peak) peak = a;
          sum += data[i] * data[i];
        }
        const rms = Math.sqrt(sum / data.length);
        const energy = Math.min(1, Math.pow(peak * 0.65 + rms * 4.5, 0.72));
        state.audioEnergy = energy;
        const arr = state.waveSamples;
        for (let i = arr.length - 1; i > 0; i--) arr[i] = arr[i - 1] * 0.92;
        arr[0] = energy;

        // Calibrate ambient noise floor over the first 250 ms
        if (vad.elapsedMs <= 250) {
          vad.noiseSum += rms;
          vad.noiseFrames += 1;
          vad.noiseFloor = Math.min(0.035, Math.max(0.004, vad.noiseSum / vad.noiseFrames));
          return;
        }

        const speechThreshold = Math.max(0.014, vad.noiseFloor * 2.8);
        const sustainThreshold = Math.max(0.011, vad.noiseFloor * 2.1);

        if (rms >= (vad.speechDetected ? sustainThreshold : speechThreshold)) {
          vad.speechStreakMs += frameMs;
          vad.silenceMs = 0;
          if (!vad.speechDetected && vad.speechStreakMs >= 90) {
            vad.speechDetected = true;
            setVoiceStatus("Escuchando", "Te escucho…");
          }
          if (vad.speechDetected) {
            vad.speechMs += frameMs;
            if (vad.pausingCueShown) {
              vad.pausingCueShown = false;
              setVoiceStatus("Escuchando", "Te escucho…");
            }
          }
        } else {
          vad.speechStreakMs = 0;
          // Track ambient floor gently during quiet moments
          vad.noiseFloor = Math.min(0.035, Math.max(0.004, vad.noiseFloor * 0.96 + rms * 0.04));

          if (vad.speechDetected) {
            vad.silenceMs += frameMs;
            const pauseTargetMs = vad.speechMs >= 1100 ? 1150 : 1550;
            if (!vad.pausingCueShown && vad.silenceMs >= 450) {
              vad.pausingCueShown = true;
              setVoiceStatus("Finalizando", "Enviando al detectar pausa…");
            }
            if (vad.silenceMs >= pauseTargetMs) {
              vad.stopping = true;
              stopVoiceAndTranscribe();
              return;
            }
          } else if (vad.elapsedMs >= 7500) {
            vad.stopping = true;
            cancelVoiceCapture("No se detectó voz");
            return;
          }
        }

        if (vad.elapsedMs >= 45000) {
          vad.stopping = true;
          stopVoiceAndTranscribe();
        }
      };

      src.connect(processor);
      processor.connect(silentGain);
      silentGain.connect(ctx.destination);
      state.mediaRecorderCtx = rec;
      state.listening = true;
      setMicActiveUI(true);
      setVoiceStatus("Escuchando", "Habla ahora — se enviará automáticamente al callar");
      if (state.activeId) {
        $("voiceOverlay").classList.remove("hidden");
      }
    } catch (err) {
      showNotice(`Micrófono no disponible: ${err.message}`, true);
    }
  }

  function releaseRecorder(rec) {
    if (!rec) return;
    rec.vad.stopping = true;
    try { rec.processor.disconnect(); } catch (_) {}
    try { rec.silentGain?.disconnect(); } catch (_) {}
    try { rec.src.disconnect(); } catch (_) {}
    try { rec.stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
    rec.ctx.close().catch(() => {});
  }

  function cancelVoiceCapture(caption) {
    const text = typeof caption === "string" ? caption : "Pulsa Alt+Space para hablar o escribe una orden abajo";
    const rec = state.mediaRecorderCtx;
    state.mediaRecorderCtx = null;
    state.listening = false;
    state.audioEnergy = 0;
    state.waveSamples.fill(0);
    setMicActiveUI(false);
    $("voiceOverlay").classList.add("hidden");
    setVoiceStatus("M.A.T.T. en línea", text);
    releaseRecorder(rec);
  }

  async function stopVoiceAndTranscribe() {
    const rec = state.mediaRecorderCtx;
    if (!rec) return;
    state.mediaRecorderCtx = null;
    state.listening = false;
    state.audioEnergy = 0;
    state.waveSamples.fill(0);
    setMicActiveUI(false);
    const rate = rec.ctx.sampleRate;
    releaseRecorder(rec);
    setVoiceStatus("Transcribiendo", "Procesando voz en local…");
    try {
      const wav = encodeWav16k(rec.chunks, rate);
      const res = await fetch("/v1/transcribe", {
        method: "POST",
        headers: headers({ "Content-Type": "audio/wav" }),
        body: wav,
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "No se pudo transcribir el audio.");
      const spoken = (data.text || "").trim();
      $("voiceOverlay").classList.add("hidden");
      if (spoken) {
        setVoiceStatus("M.A.T.T. en línea", `«${spoken}»`);
        await handleSend(spoken, { fromVoice: true });
      } else {
        setVoiceStatus("M.A.T.T. en línea", "No se detectó voz");
      }
    } catch (err) {
      $("voiceOverlay").classList.add("hidden");
      setVoiceStatus("M.A.T.T. en línea");
      showNotice(err.message, true);
    }
  }

  function drawOpticalCore(canvas, t) {
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    const cx = w / 2;
    const cy = h / 2;
    const maxR = w * 0.42;
    ctx.clearRect(0, 0, w, h);

    const active = state.listening || state.speaking;
    const energy = REDUCE_MOTION ? 0
      : state.listening ? Math.max(0.18, state.audioEnergy)
      : state.speaking ? (0.30 + 0.32 * Math.abs(Math.sin(t * 5.2)))
      : 0;

    // 0. Subtle internal optical atmosphere strictly inside the visor lens
    const ambient = ctx.createRadialGradient(cx, cy, maxR * 0.12, cx, cy, maxR * 0.96);
    ambient.addColorStop(0, `rgba(103, 227, 244, ${active ? 0.16 : 0.08})`);
    ambient.addColorStop(0.55, `rgba(103, 227, 244, ${active ? 0.05 : 0.02})`);
    ambient.addColorStop(1, "rgba(103, 227, 244, 0)");
    ctx.fillStyle = ambient;
    ctx.beginPath();
    ctx.arc(cx, cy, maxR * 0.96, 0, Math.PI * 2);
    ctx.fill();

    // 1. Outer precision azimuth ring (72 machined ticks + cardinal telemetry labels)
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2 - Math.PI / 2;
      const cardinal = i % 18 === 0;
      const major = i % 6 === 0;
      const r1 = maxR * (cardinal ? 0.80 : major ? 0.84 : 0.87);
      const r2 = maxR * (cardinal ? 0.92 : 0.90);
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
      ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
      ctx.strokeStyle = cardinal
        ? `rgba(103, 227, 244, ${0.65 + energy * 0.35})`
        : major
        ? `rgba(103, 227, 244, ${0.34 + energy * 0.35})`
        : `rgba(206, 232, 248, ${0.12 + energy * 0.16})`;
      ctx.lineWidth = cardinal ? 2.6 : 1.5;
      ctx.stroke();
    }

    ctx.font = "500 16px ui-monospace, SFMono-Regular, Menlo, monospace";
    ctx.fillStyle = `rgba(125, 198, 214, ${0.42 + energy * 0.35})`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const cardinals = [
      ["000", 0, -maxR * 0.99],
      ["090", maxR * 1.01, 0],
      ["180", 0, maxR * 0.99],
      ["270", -maxR * 1.01, 0],
    ];
    for (const [label, dx, dy] of cardinals) {
      ctx.fillText(label, cx + dx, cy + dy);
    }

    // 2. Counter-rotating segmented orbital HUD arcs (calm slow precision in standby)
    const drift = REDUCE_MOTION ? 0 : t * (active ? 0.45 : 0.10);
    const drawArcSet = (radius, segs, gap, phase, width, alpha) => {
      const span = (Math.PI * 2) / segs;
      ctx.strokeStyle = `rgba(103, 227, 244, ${alpha})`;
      ctx.lineWidth = width;
      ctx.lineCap = "butt";
      for (let s = 0; s < segs; s++) {
        const start = phase + s * span + gap / 2;
        const end = phase + (s + 1) * span - gap / 2;
        ctx.beginPath();
        ctx.arc(cx, cy, radius, start, end);
        ctx.stroke();
      }
    };
    drawArcSet(maxR * 0.74, 3, 0.44, drift, 2.8, 0.42 + energy * 0.42);
    drawArcSet(maxR * 0.60, 4, 0.36, -drift * 1.35 + 0.4, 2.0, 0.28 + energy * 0.38);

    // 3. Dual reactive acoustic wave arcs (top & bottom Mark-visor speech ribbons)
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
        ctx.strokeStyle = ribbon === 0
          ? `rgba(103, 227, 244, ${active ? 0.92 : 0.48})`
          : `rgba(186, 244, 254, ${active ? 0.54 : 0.22})`;
        ctx.lineWidth = ribbon === 0 ? 2.8 : 1.5;
        ctx.lineCap = "round";
        ctx.stroke();
      }
    };
    drawWaveArc(-Math.PI / 2, Math.PI * 0.68);
    drawWaveArc(Math.PI / 2, Math.PI * 0.68);

    // 4. Inner optical aperture hairline
    ctx.beginPath();
    ctx.arc(cx, cy, maxR * 0.44, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(103, 227, 244, ${0.32 + energy * 0.48})`;
    ctx.lineWidth = 1.8;
    ctx.stroke();
  }

  function animateCore(ts) {
    const t = (ts || 0) / 1000;
    if (!$("visorHome").classList.contains("hidden")) {
      drawOpticalCore($("visorCanvas"), t);
    }
    if (!$("voiceOverlay").classList.contains("hidden")) {
      drawOpticalCore($("overlayCanvas"), t);
    }
    if (!REDUCE_MOTION) requestAnimationFrame(animateCore);
  }

  /* ---- New Thread Modal ---- */
  function openNewModal(defaultProvider = "openai", defaultLocalMode = "auto") {
    $("newProvider").value = defaultProvider;
    $("newLocalMode").value = defaultLocalMode;
    $("newLocalModeWrap").classList.toggle("hidden", defaultProvider !== "local");
    $("newTitle").value = "";
    $("newModal").classList.remove("hidden");
    $("newTitle").focus();
  }

  /* ---- Ctrl+K Command Palette ---- */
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
      btn.addEventListener("click", () => {
        $("paletteModal").classList.add("hidden");
        item.run();
      });
      list.appendChild(btn);
    }
  }

  async function setVramMode(mode) {
    try {
      const res = await api("/v1/vram/mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
      showNotice(`Política VRAM cambiada a ${res.mode}.`, false, 3500);
      await syncAll();
    } catch (err) {
      showNotice(err.message, true);
    }
  }

  async function unloadVram() {
    try {
      const res = await api("/v1/voice/unload", { method: "POST" });
      showNotice(`Liberado: ${(res.unloaded || []).join(", ") || "ya en reposo"} (0 MiB VRAM).`, false, 3500);
      await syncAll();
    } catch (err) {
      showNotice(err.message, true);
    }
  }

  /* ---- Wire UI Events ---- */
  function wireEvents() {
    $("sidebarToggleBtn").addEventListener("click", () => {
      state.sidebarCollapsed = !state.sidebarCollapsed;
      applySidebarState();
    });
    $("brandBtn").addEventListener("click", showVisorHome);
    $("paletteBtn").addEventListener("click", openPalette);
    $("telemetryBtn").addEventListener("click", () => {
      if (state.drawerOpen && state.drawerTab === "system") closeDrawer();
      else openDrawer("system");
    });
    $("drawerToggleBtn").addEventListener("click", () => {
      if (state.drawerOpen) closeDrawer();
      else openDrawer(state.drawerTab || "system");
    });
    $("drawerCloseBtn").addEventListener("click", closeDrawer);

    document.querySelectorAll(".drawer-tab").forEach((btn) => {
      btn.addEventListener("click", () => openDrawer(btn.dataset.tab));
    });

    $("homeMicBtn").addEventListener("click", toggleVoice);
    $("dockMicBtn").addEventListener("click", toggleVoice);
    $("overlayMicBtn").addEventListener("click", toggleVoice);
    $("overlayCancelBtn").addEventListener("click", cancelVoiceCapture);

    $("quickNewAgyBtn").addEventListener("click", () => openNewModal("gemini"));
    $("quickLocalBtn").addEventListener("click", () => openDrawer("studio"));
    $("quickSystemBtn").addEventListener("click", () => openDrawer("system"));

    $("openDiffBtn").addEventListener("click", () => openDrawer("diff"));
    $("refreshBtn").addEventListener("click", syncAll);

    $("muteBtn").addEventListener("click", () => {
      state.muted = !state.muted;
      if (state.muted) stopSpeech();
      $("muteBtn").setAttribute("aria-pressed", state.muted ? "true" : "false");
      $("muteSvgOn").classList.toggle("hidden", state.muted);
      $("muteSvgOff").classList.toggle("hidden", !state.muted);
    });

    $("fastModeCheck").addEventListener("change", (ev) => {
      ev.target.closest(".mode-switch")?.classList.toggle("checked", ev.target.checked);
    });

    $("threadSearch").addEventListener("input", (ev) => {
      state.searchQuery = ev.target.value;
      renderThreadList();
    });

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
      const text = $("composerInput").value;
      if (!text.trim() && !state.pendingAttachment) return;
      $("composerInput").value = "";
      await handleSend(text);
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
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        $("composerForm").requestSubmit();
      }
    });

    $("newThreadBtn").addEventListener("click", () => openNewModal("openai"));
    $("newModalClose").addEventListener("click", () => $("newModal").classList.add("hidden"));
    $("newCancelBtn").addEventListener("click", () => $("newModal").classList.add("hidden"));
    $("newProvider").addEventListener("change", (ev) => {
      $("newLocalModeWrap").classList.toggle("hidden", ev.target.value !== "local");
    });
    $("newThreadForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const provider = $("newProvider").value;
      const body = {
        id: uuidv4(),
        persona: $("newPersona").value,
        provider,
        title: $("newTitle").value.trim(),
      };
      if (provider === "local") body.model = $("newLocalMode").value;
      try {
        const created = await api("/v1/conversations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        $("newModal").classList.add("hidden");
        await syncAll();
        await openThread(created.id);
      } catch (err) {
        showNotice(err.message, true);
      }
    });

    $("paletteInput").addEventListener("input", (ev) => renderPalette(ev.target.value));
    $("paletteModal").addEventListener("click", (ev) => {
      if (ev.target === $("paletteModal")) $("paletteModal").classList.add("hidden");
    });
    $("newModal").addEventListener("click", (ev) => {
      if (ev.target === $("newModal")) $("newModal").classList.add("hidden");
    });

    document.addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        openPalette();
      } else if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "b") {
        ev.preventDefault();
        state.sidebarCollapsed = !state.sidebarCollapsed;
        applySidebarState();
      } else if (ev.altKey && ev.code === "Space") {
        ev.preventDefault();
        toggleVoice();
      } else if (ev.key === "Escape") {
        if (state.listening) cancelVoiceCapture();
        $("paletteModal").classList.add("hidden");
        $("newModal").classList.add("hidden");
      }
    });
  }

  wireEvents();
  applySidebarState();
  drawOpticalCore($("visorCanvas"), 0);
  if (!REDUCE_MOTION) requestAnimationFrame(animateCore);
  syncAll();
  connectSSE();
})();
