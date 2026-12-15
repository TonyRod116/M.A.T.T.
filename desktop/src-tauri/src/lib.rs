mod audio;
mod gateway;
mod hud;
mod tray;

use audio::{ChimeKind, VoiceEngine};
use gateway::GatewayClient;
use serde_json::{json, Value};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, State, WindowEvent};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

pub struct AppState {
    pub gateway: GatewayClient,
    pub voice: Arc<VoiceEngine>,
    pub voice_session_gen: Arc<AtomicU64>,
    pub active_thread_id: Mutex<Option<String>>,
    pub active_persona: Mutex<String>,
    pub fast_mode: Mutex<bool>,
}

fn is_session_current(session_gen: &AtomicU64, expected: u64) -> bool {
    session_gen.load(Ordering::SeqCst) == expected
}

fn emit_hud_state(
    app: &AppHandle,
    state: &str,
    caption: &str,
    choices: Value,
    route_label: Option<&str>,
) {
    let _ = app.emit(
        "hud-state",
        json!({
            "state": state,
            "caption": caption,
            "choices": choices,
            "route_label": route_label.unwrap_or(""),
        }),
    );
}

fn speak_on_engine(
    app: AppHandle,
    gateway: GatewayClient,
    voice: Arc<VoiceEngine>,
    text: String,
    persona: String,
    auto_hide_hud: bool,
) {
    if voice.is_muted() || text.trim().is_empty() {
        if auto_hide_hud {
            schedule_hud_autohide(app, voice, 2200);
        }
        return;
    }
    let gen = voice.stop_speech();
    let app_for_done = app.clone();
    let voice_for_done = voice.clone();
    std::thread::spawn(move || {
        match gateway.fetch_speak_wav(&text, &persona, "es") {
            Ok(wav) => {
                voice.play_wav_checked(gen, wav, move || {
                    if auto_hide_hud {
                        schedule_hud_autohide(app_for_done, voice_for_done, 2000);
                    }
                });
            }
            Err(_) => {
                if auto_hide_hud {
                    schedule_hud_autohide(app_for_done, voice_for_done, 2600);
                }
            }
        }
    });
}

fn schedule_hud_autohide(app: AppHandle, voice: Arc<VoiceEngine>, delay_ms: u64) {
    let gen_before = voice.current_speech_gen();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(delay_ms));
        if !voice.is_listening()
            && !voice.is_speaking()
            && voice.current_speech_gen() == gen_before
        {
            hud::hide_hud(&app);
        }
    });
}

/// Core global voice cycle triggered by Alt+Space anywhere in Windows, tray, or mic buttons.
pub fn trigger_voice_session(app: &AppHandle, from_cockpit: bool) {
    let state = app.state::<AppState>();
    if state.voice.is_listening() {
        state.voice.finish_capture();
        return;
    }

    let show_floating = !from_cockpit
        || !app
            .get_webview_window("main")
            .and_then(|w| w.is_focused().ok())
            .unwrap_or(false);

    // Capture foreground Windows window title BEFORE showing the HUD (zero focus theft, 100% local).
    let active_window = hud::capture_foreground_window_title();

    if show_floating {
        hud::show_center_hud(app);
    }
    emit_hud_state(
        app,
        "listening",
        "Habla ahora — se enviará automáticamente al terminar",
        json!([]),
        None,
    );

    let app_cb = app.clone();
    let gateway = state.gateway.clone();
    let voice = state.voice.clone();
    let session_gen = state.voice_session_gen.clone();
    let my_session = session_gen.fetch_add(1, Ordering::SeqCst) + 1;
    let active_id = state.active_thread_id.lock().ok().and_then(|g| g.clone());
    let active_persona = state
        .active_persona
        .lock()
        .ok()
        .map(|g| g.clone())
        .unwrap_or_else(|| "jarvis".to_string());
    let fast_mode = state.fast_mode.lock().ok().map(|g| *g).unwrap_or(false);

    let res = state.voice.start_capture(app.clone(), move |maybe_wav| {
        if !is_session_current(&session_gen, my_session) {
            return;
        }
        let Some(wav) = maybe_wav else {
            emit_hud_state(&app_cb, "idle", "No se detectó voz", json!([]), None);
            if show_floating {
                schedule_hud_autohide(app_cb, voice, 1400);
            }
            return;
        };
        voice.play_chime(ChimeKind::Send);
        emit_hud_state(
            &app_cb,
            "transcribing",
            "Procesando voz en local…",
            json!([]),
            None,
        );

        let spoken = match gateway.transcribe_wav(&wav) {
            Ok(t) if !t.is_empty() => t,
            Ok(_) => {
                if !is_session_current(&session_gen, my_session) {
                    return;
                }
                emit_hud_state(&app_cb, "idle", "No se detectó voz", json!([]), None);
                if show_floating {
                    schedule_hud_autohide(app_cb, voice, 1400);
                }
                return;
            }
            Err(err) => {
                if !is_session_current(&session_gen, my_session) {
                    return;
                }
                emit_hud_state(&app_cb, "error", &err, json!([]), None);
                if show_floating {
                    schedule_hud_autohide(app_cb, voice, 3200);
                }
                return;
            }
        };
        if !is_session_current(&session_gen, my_session) {
            return;
        }

        emit_hud_state(
            &app_cb,
            "routing",
            &format!("«{}»", spoken),
            json!([]),
            None,
        );
        let _ = app_cb.emit("matt-transcript", json!({ "text": spoken }));

        // Fast Capa 1 mode (0 quota, 0 VRAM, grounded in live world manifest)
        if fast_mode {
            let mut body = json!({ "text": spoken, "persona": active_persona, "language": "es" });
            if let Some(ref win_title) = active_window {
                body["activeWindow"] = json!(win_title);
            }
            match gateway.request_json("POST", "/v1/fast/chat", Some(body)) {
                Ok(reply) => {
                    if !is_session_current(&session_gen, my_session) {
                        return;
                    }
                    let ans = reply
                        .get("text")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    emit_hud_state(
                        &app_cb,
                        "speaking",
                        &ans,
                        json!([]),
                        Some("Capa 1 · 0 cuota · 0 VRAM"),
                    );
                    speak_on_engine(app_cb, gateway, voice, ans, active_persona, show_floating);
                }
                Err(err) => {
                    emit_hud_state(&app_cb, "error", &err, json!([]), None);
                    if show_floating {
                        schedule_hud_autohide(app_cb, voice, 3000);
                    }
                }
            }
            return;
        }

        // Hybrid 3-level M.A.T.T. orchestrator (Level 0 deterministic -> Level 1 Capa 1 JSON -> Level 2 Guardrails)
        let mut req = json!({
            "text": spoken,
            "language": "es",
            "speak": true,
            "createInRepo": true,
            "voiceControls": true,
        });
        if !show_floating {
            if let Some(ref cid) = active_id {
                req["focus"] = json!(cid);
            }
        }
        if let Some(ref win_title) = active_window {
            req["activeWindow"] = json!(win_title);
        }

        match gateway.request_json("POST", "/v1/orchestrate", Some(req)) {
            Ok(plan) => {
                if !is_session_current(&session_gen, my_session) {
                    return;
                }
                let action = plan.get("action").and_then(|v| v.as_str()).unwrap_or("");
                let route_label = plan.get("route_label").and_then(|v| v.as_str());
                let ui_action = plan.get("ui_action").and_then(|v| v.as_str());

                if let Some(drawer) = ui_action {
                    let _ = app_cb.emit("matt-ui-action", json!({ "drawer": drawer }));
                }

                // 1. Instant Capa 1 answer or live system telemetry/control
                if action == "fast_answer" || action == "system_action" {
                    let msg = plan
                        .get("answer")
                        .or_else(|| plan.get("prompt"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("Listo, Tony.")
                        .to_string();
                    let sys_action = plan
                        .get("systemAction")
                        .and_then(|v| v.as_str())
                        .unwrap_or("");
                    if sys_action == "open_drawer" && show_floating {
                        hud::show_cockpit(&app_cb);
                        hud::hide_hud(&app_cb);
                    }
                    if sys_action == "vram_mode" || sys_action == "vram_unload" || sys_action == "memory_saved" || sys_action == "memory_deleted" {
                        let _ = app_cb.emit("matt-ui-action", json!({ "sync": true }));
                    }
                    if sys_action == "export_document" {
                        if let Some(fname) = plan.get("export").and_then(|e| e.get("name")).and_then(|v| v.as_str()) {
                            if let Ok(tok) = gateway.ensure_connected() {
                                let url = format!("{}/v1/exports/{}?token={}", gateway.base_url(), fname, tok);
                                let _ = tauri_plugin_opener::OpenerExt::opener(&app_cb).open_url(url, None::<&str>);
                            }
                        }
                    }
                    emit_hud_state(&app_cb, "speaking", &msg, json!([]), route_label);
                    speak_on_engine(
                        app_cb,
                        gateway,
                        voice,
                        msg,
                        "jarvis".to_string(),
                        show_floating && sys_action != "open_drawer",
                    );
                    return;
                }

                // 2. Local Studio / Hermes specialist launch (0 cloud quota)
                if action == "local_studio" {
                    let local_mode = plan
                        .get("local_mode")
                        .and_then(|v| v.as_str())
                        .unwrap_or("auto");
                    let local_profile = plan
                        .get("local_profile")
                        .and_then(|v| v.as_str())
                        .unwrap_or("smart");
                    let title = plan
                        .get("title")
                        .and_then(|v| v.as_str())
                        .unwrap_or(&spoken);
                    let instr = plan
                        .get("instruction")
                        .and_then(|v| v.as_str())
                        .unwrap_or(&spoken);
                    let cid = simple_uuid_v4();
                    let created = gateway.request_json(
                        "POST",
                        "/v1/conversations",
                        Some(json!({
                            "id": cid,
                            "persona": "jarvis",
                            "provider": "local",
                            "model": local_mode,
                            "title": title,
                        })),
                    );
                    if created.is_ok() {
                        let _ = gateway.request_json(
                            "POST",
                            "/v1/jobs",
                            Some(json!({
                                "id": simple_uuid_v4(),
                                "persona": "jarvis",
                                "text": instr,
                                "fast": false,
                                "conversation": cid,
                                "profile": local_profile,
                            })),
                        );
                        let _ = app_cb.emit("matt-open-thread", json!({ "id": cid }));
                    }
                    let msg = plan
                        .get("prompt")
                        .and_then(|v| v.as_str())
                        .unwrap_or("Lanzando en estudio local, Tony.")
                        .to_string();
                    emit_hud_state(&app_cb, "speaking", &msg, json!([]), route_label);
                    speak_on_engine(
                        app_cb,
                        gateway,
                        voice,
                        msg,
                        "jarvis".to_string(),
                        show_floating,
                    );
                    return;
                }

                // 3. New conversation in workspace/repo
                if action == "new" {
                    let persona = plan
                        .get("persona")
                        .and_then(|v| v.as_str())
                        .unwrap_or("jarvis")
                        .to_string();
                    let provider = plan
                        .get("provider")
                        .and_then(|v| v.as_str())
                        .unwrap_or("openai");
                    let title = plan
                        .get("title")
                        .and_then(|v| v.as_str())
                        .unwrap_or(&spoken);
                    let cid = simple_uuid_v4();
                    let mut conv_body = json!({
                        "id": cid,
                        "persona": persona,
                        "provider": provider,
                        "title": title,
                    });
                    if let Some(repo) = plan.get("repository").and_then(|v| v.as_str()) {
                        conv_body["repository"] = json!(repo);
                    }
                    if let Some(m) = plan.get("model").and_then(|v| v.as_str()) {
                        conv_body["model"] = json!(m);
                    }
                    if let Some(e) = plan.get("effort").and_then(|v| v.as_str()) {
                        conv_body["effort"] = json!(e);
                    }
                    if gateway
                        .request_json("POST", "/v1/conversations", Some(conv_body))
                        .is_ok()
                    {
                        let _ = app_cb.emit("matt-open-thread", json!({ "id": cid }));
                        let open_only = plan
                            .get("openOnly")
                            .and_then(|v| v.as_bool())
                            .unwrap_or(false);
                        if !open_only {
                            if let Some(instr) = plan.get("instruction").and_then(|v| v.as_str()) {
                                let _ = gateway.request_json(
                                    "POST",
                                    "/v1/jobs",
                                    Some(json!({
                                        "id": simple_uuid_v4(),
                                        "persona": persona,
                                        "text": instr,
                                        "fast": false,
                                        "conversation": cid,
                                    })),
                                );
                            }
                        }
                    }
                    let msg = plan
                        .get("prompt")
                        .and_then(|v| v.as_str())
                        .unwrap_or("Nuevo hilo creado, Tony.")
                        .to_string();
                    emit_hud_state(&app_cb, "speaking", &msg, json!([]), route_label);
                    speak_on_engine(app_cb, gateway, voice, msg, persona, show_floating);
                    return;
                }

                // 4. Open or resume an existing conversation
                if let Some(conv) = plan.get("conversation").and_then(|v| v.as_object()) {
                    if let Some(cid) = conv.get("id").and_then(|v| v.as_str()) {
                        let persona = conv
                            .get("persona")
                            .and_then(|v| v.as_str())
                            .unwrap_or("jarvis")
                            .to_string();
                        let _ = app_cb.emit("matt-open-thread", json!({ "id": cid }));
                        if let Some(instr) = plan.get("instruction").and_then(|v| v.as_str()) {
                            if action == "resume" {
                                let _ = gateway.request_json(
                                    "POST",
                                    "/v1/jobs",
                                    Some(json!({
                                        "id": simple_uuid_v4(),
                                        "persona": persona,
                                        "text": instr,
                                        "fast": false,
                                        "conversation": cid,
                                    })),
                                );
                                let confirm = format!("Enviado: {}", instr);
                                emit_hud_state(
                                    &app_cb,
                                    "speaking",
                                    &confirm,
                                    json!([]),
                                    route_label,
                                );
                                speak_on_engine(
                                    app_cb,
                                    gateway,
                                    voice,
                                    "Enseguida Tony, ya lo tienes en marcha.".to_string(),
                                    persona,
                                    show_floating,
                                );
                                return;
                            }
                        }
                        if let Some(prompt) = plan.get("prompt").and_then(|v| v.as_str()) {
                            emit_hud_state(&app_cb, "speaking", prompt, json!([]), route_label);
                            if ui_action.is_some() && show_floating {
                                hud::show_cockpit(&app_cb);
                            }
                            speak_on_engine(
                                app_cb,
                                gateway,
                                voice,
                                prompt.to_string(),
                                persona,
                                show_floating,
                            );
                            return;
                        }
                        if show_floating {
                            hud::show_cockpit(&app_cb);
                            hud::hide_hud(&app_cb);
                        }
                        return;
                    }
                }

                // 5. Browse / choose / report
                let choices = plan.get("choices").cloned().unwrap_or_else(|| json!([]));
                let has_choices = choices.as_array().map(|a| !a.is_empty()).unwrap_or(false);
                let prompt = plan
                    .get("prompt")
                    .and_then(|v| v.as_str())
                    .unwrap_or("Listo.")
                    .to_string();
                emit_hud_state(&app_cb, "speaking", &prompt, choices, route_label);
                speak_on_engine(
                    app_cb,
                    gateway,
                    voice,
                    prompt,
                    "jarvis".to_string(),
                    show_floating && !has_choices,
                );
            }
            Err(err) => {
                if !is_session_current(&session_gen, my_session) {
                    return;
                }
                emit_hud_state(&app_cb, "error", &err, json!([]), None);
                if show_floating {
                    schedule_hud_autohide(app_cb, voice, 3200);
                }
            }
        }
    });

    if let Err(err) = res {
        emit_hud_state(app, "error", &err, json!([]), None);
        if show_floating {
            schedule_hud_autohide(app.clone(), state.voice.clone(), 3000);
        }
    }
}

fn simple_uuid_v4() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};
    static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let seq = COUNTER.fetch_add(1, std::sync::atomic::Ordering::Relaxed) as u128;
    let mut x = nanos ^ (seq.wrapping_mul(0x9e3779b97f4a7c15)) ^ ((std::process::id() as u128) << 64);
    let mut bytes = [0u8; 16];
    for chunk in bytes.chunks_mut(8) {
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        let v = (x as u64).wrapping_mul(0x2545F4914F6CDD1D);
        chunk.copy_from_slice(&v.to_le_bytes());
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    format!(
        "{:02x}{:02x}{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}{:02x}{:02x}{:02x}{:02x}",
        bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5], bytes[6], bytes[7],
        bytes[8], bytes[9], bytes[10], bytes[11], bytes[12], bytes[13], bytes[14], bytes[15]
    )
}

/* ---------------- Tauri IPC Commands ---------------- */

#[tauri::command]
fn gateway_request(
    state: State<'_, AppState>,
    method: String,
    path: String,
    body: Option<Value>,
) -> Result<Value, String> {
    state.gateway.request_json(&method, &path, body)
}

#[tauri::command]
fn gateway_file_url(state: State<'_, AppState>, name: String) -> Result<String, String> {
    let tok = state.gateway.ensure_connected()?;
    Ok(format!(
        "{}/v1/local/file/{}?token={}",
        state.gateway.base_url(),
        name,
        tok
    ))
}

#[tauri::command]
fn gateway_export_url(state: State<'_, AppState>, name: String) -> Result<String, String> {
    let tok = state.gateway.ensure_connected()?;
    Ok(format!(
        "{}/v1/exports/{}?token={}",
        state.gateway.base_url(),
        name,
        tok
    ))
}

#[tauri::command]
fn gateway_upload_attachment(
    state: State<'_, AppState>,
    filename: String,
    bytes: Vec<u8>,
) -> Result<Value, String> {
    state.gateway.upload_attachment(&filename, &bytes)
}

#[tauri::command]
fn set_active_context(
    state: State<'_, AppState>,
    thread_id: Option<String>,
    persona: Option<String>,
    fast_mode: Option<bool>,
) {
    if let Ok(mut g) = state.active_thread_id.lock() {
        *g = thread_id;
    }
    if let Some(p) = persona {
        if let Ok(mut g) = state.active_persona.lock() {
            *g = p;
        }
    }
    if let Some(f) = fast_mode {
        if let Ok(mut g) = state.fast_mode.lock() {
            *g = f;
        }
    }
}

#[tauri::command]
fn toggle_voice_cmd(app: AppHandle, from_cockpit: bool) {
    trigger_voice_session(&app, from_cockpit);
}

#[tauri::command]
fn cancel_voice_cmd(app: AppHandle, state: State<'_, AppState>) {
    state.voice_session_gen.fetch_add(1, Ordering::SeqCst);
    state.voice.cancel_capture();
    state.voice.stop_speech();
    emit_hud_state(&app, "idle", "", json!([]), None);
    hud::hide_hud(&app);
}

#[tauri::command]
fn speak_text_cmd(
    app: AppHandle,
    state: State<'_, AppState>,
    text: String,
    persona: Option<String>,
) {
    speak_on_engine(
        app,
        state.gateway.clone(),
        state.voice.clone(),
        text,
        persona.unwrap_or_else(|| "jarvis".to_string()),
        false,
    );
}

#[tauri::command]
fn stop_speech_cmd(state: State<'_, AppState>) {
    state.voice.stop_speech();
}

#[tauri::command]
fn set_muted_cmd(state: State<'_, AppState>, muted: bool) -> bool {
    state.voice.set_muted(muted);
    state.voice.is_muted()
}

#[tauri::command]
fn open_cockpit_cmd(app: AppHandle, thread_id: Option<String>) {
    hud::hide_hud(&app);
    hud::show_cockpit(&app);
    if let Some(id) = thread_id {
        let _ = app.emit("matt-open-thread", json!({ "id": id }));
    }
}

#[tauri::command]
fn hide_hud_cmd(app: AppHandle) {
    hud::hide_hud(&app);
}

#[tauri::command]
fn hide_cockpit_to_tray(app: AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.hide();
    }
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            hud::show_cockpit(app);
        }))
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_denylist(&["hud"])
                .build(),
        )
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    if event.state == ShortcutState::Pressed {
                        trigger_voice_session(app, false);
                    }
                })
                .build(),
        )
        .setup(|app| {
            let handle = app.handle().clone();
            let gateway = GatewayClient::new();
            let voice = Arc::new(VoiceEngine::new(handle.clone()));

            let voice_session_gen = Arc::new(AtomicU64::new(0));
            app.manage(AppState {
                gateway: gateway.clone(),
                voice: voice.clone(),
                voice_session_gen: voice_session_gen.clone(),
                active_thread_id: Mutex::new(None),
                active_persona: Mutex::new("jarvis".to_string()),
                fast_mode: Mutex::new(false),
            });

            if let Some(main_win) = app.get_webview_window("main") {
                hud::apply_cockpit_vibrancy(&main_win);
                let main_clone = main_win.clone();
                main_win.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        // Hide to system tray instead of killing the global Alt+Space HUD.
                        api.prevent_close();
                        let _ = main_clone.hide();
                    }
                });
            }

            if let Some(hud_win) = app.get_webview_window("hud") {
                hud::configure_hud_window(&hud_win);
                let hud_app = handle.clone();
                let hud_voice = voice.clone();
                let hud_gen = voice_session_gen.clone();
                hud_win.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        hud_gen.fetch_add(1, Ordering::SeqCst);
                        hud_voice.cancel_capture();
                        hud_voice.stop_speech();
                        hud::hide_hud(&hud_app);
                    }
                });
            }

            let shortcut = Shortcut::new(Some(Modifiers::ALT), Code::Space);
            let _ = app.global_shortcut().register(shortcut);

            let _ = tray::setup_tray(&handle, gateway.clone(), |app_h| {
                trigger_voice_session(app_h, false);
            });

            gateway::spawn_sse_watcher(handle, gateway);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            gateway_request,
            gateway_file_url,
            gateway_export_url,
            gateway_upload_attachment,
            set_active_context,
            toggle_voice_cmd,
            cancel_voice_cmd,
            speak_text_cmd,
            stop_speech_cmd,
            set_muted_cmd,
            open_cockpit_cmd,
            hide_hud_cmd,
            hide_cockpit_to_tray,
        ])
        .run(tauri::generate_context!())
        .expect("Failed to start M.A.T.T. Desktop");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn session_generation_invalidates_cancelled_voice_run() {
        let gen = AtomicU64::new(0);
        let run1 = gen.fetch_add(1, Ordering::SeqCst) + 1;
        assert!(is_session_current(&gen, run1));
        // Simulates cancel_voice_cmd incrementing the session generation
        gen.fetch_add(1, Ordering::SeqCst);
        assert!(!is_session_current(&gen, run1));
    }
}
