/* Center-Screen Floating M.A.T.T. Visor HUD Controller (Window 1) */
(() => {
  "use strict";

  const TAURI = window.__TAURI__;
  const invoke = (cmd, args = {}) => (TAURI?.core?.invoke ? TAURI.core.invoke(cmd, args) : Promise.resolve(null));
  const listen = (ev, cb) => (TAURI?.event?.listen ? TAURI.event.listen(ev, cb) : Promise.resolve(() => {}));
  const REDUCE_MOTION = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const SPACE_LABEL = { jarvis: "M.A.T.T.", roberto: "BuildApp", trading: "Trading", rato: "RaS", local: "Local" };
  const PROVIDER_LABEL = { openai: "Codex", claude: "Claude", gemini: "Antigravity", local: "Local" };

  const state = {
    listening: true,
    speaking: false,
    energy: 0,
    waveSamples: new Float32Array(28),
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(text) {
    return String(text || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function renderChoices(choices) {
    const box = $("hudChoices");
    const root = $("hudFloat");
    box.innerHTML = "";
    if (!Array.isArray(choices) || !choices.length) {
      box.classList.add("hidden");
      if (root) root.classList.remove("has-choices");
      return;
    }
    const items = choices.slice(0, 12);
    for (let i = 0; i < items.length; i++) {
      const row = items[i];
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "hud-choice-btn";
      const sp = row.provider === "local" ? "Local" : (SPACE_LABEL[row.persona] || "M.A.T.T.");
      const pr = PROVIDER_LABEL[row.provider] || row.provider || "";
      btn.innerHTML = `<span class="hud-choice-left"><span class="hud-choice-idx">${i + 1}</span><span class="hud-choice-title">${escapeHtml(row.title)}</span></span><small>${escapeHtml(sp === pr ? sp : `${sp} · ${pr}`)}</small>`;
      btn.addEventListener("click", () => invoke("open_cockpit_cmd", { threadId: row.id }));
      box.appendChild(btn);
    }
    box.scrollTop = 0;
    box.classList.remove("hidden");
    if (root) root.classList.add("has-choices");
  }

  function drawCore(ts) {
    const canvas = $("hudCanvas");
    if (canvas) {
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
        : state.listening ? Math.max(0.20, state.energy)
        : state.speaking ? (0.34 + 0.34 * Math.abs(Math.sin(t * 5.2)))
        : 0;

      const ambient = ctx.createRadialGradient(cx, cy, maxR * 0.12, cx, cy, maxR * 0.96);
      ambient.addColorStop(0, `rgba(103, 227, 244, ${active ? 0.18 : 0.08})`);
      ambient.addColorStop(0.58, `rgba(103, 227, 244, ${active ? 0.06 : 0.02})`);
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
        ctx.strokeStyle = cardinal
          ? `rgba(103, 227, 244, ${0.65 + energy * 0.35})`
          : major
          ? `rgba(103, 227, 244, ${0.34 + energy * 0.35})`
          : `rgba(206, 232, 248, ${0.12 + energy * 0.16})`;
        ctx.lineWidth = cardinal ? 2.6 : 1.5;
        ctx.stroke();
      }

      ctx.font = "500 16px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.fillStyle = `rgba(125, 198, 214, ${0.46 + energy * 0.34})`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (const [label, dx, dy] of [["000", 0, -maxR * 0.99], ["090", maxR * 1.01, 0], ["180", 0, maxR * 0.99], ["270", -maxR * 1.01, 0]]) {
        ctx.fillText(label, cx + dx, cy + dy);
      }

      const drift = REDUCE_MOTION ? 0 : t * (active ? 0.48 : 0.12);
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
      drawArcSet(maxR * 0.74, 3, 0.44, drift, 2.8, 0.44 + energy * 0.44);
      drawArcSet(maxR * 0.60, 4, 0.36, -drift * 1.35 + 0.4, 2.0, 0.30 + energy * 0.38);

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
            const disp = idleRipple + (ribbon === 0 ? 26 : 15) * liveAmp * envelope * harmonic;
            const ang = centerAngle - spread / 2 + u * spread;
            const rr = waveR + disp;
            const x = cx + Math.cos(ang) * rr;
            const y = cy + Math.sin(ang) * rr;
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
          }
          ctx.strokeStyle = ribbon === 0
            ? `rgba(103, 227, 244, ${active ? 0.94 : 0.48})`
            : `rgba(186, 244, 254, ${active ? 0.56 : 0.22})`;
          ctx.lineWidth = ribbon === 0 ? 3.0 : 1.6;
          ctx.lineCap = "round";
          ctx.stroke();
        }
      };
      drawWaveArc(-Math.PI / 2, Math.PI * 0.68);
      drawWaveArc(Math.PI / 2, Math.PI * 0.68);

      ctx.beginPath();
      ctx.arc(cx, cy, maxR * 0.44, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(103, 227, 244, ${0.34 + energy * 0.48})`;
      ctx.lineWidth = 1.8;
      ctx.stroke();
    }
    if (!REDUCE_MOTION) requestAnimationFrame(drawCore);
  }

  listen("hud-audio", ({ payload }) => {
    const energy = Number(payload?.energy || 0);
    const phase = payload?.phase || "idle";
    state.energy = energy;
    state.listening = phase !== "idle";
    $("hudMicBtn").classList.toggle("listening", state.listening);
    for (let i = state.waveSamples.length - 1; i > 0; i--) state.waveSamples[i] = state.waveSamples[i - 1] * 0.92;
    state.waveSamples[0] = energy;

    if (phase === "pausing") {
      $("hudPhaseTag").textContent = "Finalizando";
      $("hudHeadline").textContent = "Finalizando";
      $("hudCaption").textContent = "Enviando al detectar pausa…";
    } else if (phase === "speaking") {
      $("hudPhaseTag").textContent = "Voz detectada";
      $("hudHeadline").textContent = "Escuchando";
      $("hudCaption").textContent = "Te escucho…";
    }
  });

  listen("hud-speaking", ({ payload }) => {
    state.speaking = Boolean(payload);
    if (state.speaking) {
      $("hudPhaseTag").textContent = "Hablando";
      $("hudHeadline").textContent = "M.A.T.T.";
    }
  });

  listen("hud-state", ({ payload }) => {
    const st = payload?.state || "idle";
    const cap = payload?.caption || "";
    const routeLabel = payload?.route_label || "";
    const labels = {
      listening: ["Escuchando", "Escuchando"],
      transcribing: ["Transcribiendo", "Procesando"],
      routing: ["Enrutando", "Enrutando"],
      speaking: ["M.A.T.T.", "Respuesta"],
      error: ["Aviso", "Error"],
      idle: ["M.A.T.T.", "En línea"],
    };
    const [head, tag] = labels[st] || ["M.A.T.T.", "En línea"];
    $("hudHeadline").textContent = head;
    $("hudPhaseTag").textContent = tag;
    if (cap) $("hudCaption").textContent = cap;
    const routeEl = $("hudRouteTag");
    if (routeEl) {
      routeEl.textContent = routeLabel;
      routeEl.classList.toggle("hidden", !routeLabel);
    }
    $("hudMicBtn").classList.toggle("listening", st === "listening");
    renderChoices(payload?.choices || []);
  });

  function dismissHud() {
    state.listening = false;
    state.speaking = false;
    invoke("cancel_voice_cmd").catch(() => invoke("hide_hud_cmd"));
  }

  $("hudMicBtn").addEventListener("click", () => invoke("toggle_voice_cmd", { fromCockpit: false }));
  $("hudOpenBtn").addEventListener("click", () => invoke("open_cockpit_cmd", { threadId: null }));
  $("hudCloseBtn").addEventListener("click", dismissHud);
  if ($("hudCloseXBtn")) $("hudCloseXBtn").addEventListener("click", dismissHud);

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") dismissHud();
  });

  drawCore(0);
})();
