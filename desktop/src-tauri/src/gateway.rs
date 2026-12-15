use serde_json::{json, Value};
use std::io::{BufRead, BufReader};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_notification::NotificationExt;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

const DEFAULT_BASE_URL: &str = "http://127.0.0.1:8794";

#[derive(Clone)]
pub struct GatewayClient {
    base_url: String,
    token: Arc<Mutex<Option<String>>>,
    agent: ureq::Agent,
}

impl GatewayClient {
    pub fn new() -> Self {
        let base_url = std::env::var("MATT_GATEWAY_URL")
            .ok()
            .filter(|v| !v.trim().is_empty())
            .unwrap_or_else(|| DEFAULT_BASE_URL.to_string())
            .trim_end_matches('/')
            .to_string();
        let agent = ureq::AgentBuilder::new()
            .timeout_connect(Duration::from_secs(3))
            .timeout_read(Duration::from_secs(90))
            .timeout_write(Duration::from_secs(30))
            .build();
        Self {
            base_url,
            token: Arc::new(Mutex::new(None)),
            agent,
        }
    }

    pub fn base_url(&self) -> &str {
        &self.base_url
    }

    pub fn cached_token(&self) -> Option<String> {
        self.token.lock().ok().and_then(|g| g.clone())
    }

    fn set_token(&self, tok: String) {
        if let Ok(mut g) = self.token.lock() {
            *g = Some(tok);
        }
    }

    /// Fetch the loopback token from /desktop; if the WSL gateway is down on Windows, start it automatically.
    pub fn ensure_connected(&self) -> Result<String, String> {
        if let Some(tok) = self.cached_token() {
            if self.ping_with_token(&tok) {
                return Ok(tok);
            }
        }
        if let Ok(tok) = self.fetch_loopback_token() {
            self.set_token(tok.clone());
            return Ok(tok);
        }
        self.try_start_wsl_service();
        for _ in 0..10 {
            std::thread::sleep(Duration::from_millis(500));
            if let Ok(tok) = self.fetch_loopback_token() {
                self.set_token(tok.clone());
                return Ok(tok);
            }
        }
        Err("No se pudo conectar con matt-local.service en 127.0.0.1:8794.".to_string())
    }

    fn ping_with_token(&self, tok: &str) -> bool {
        let url = format!("{}/v1/health", self.base_url);
        self.agent
            .get(&url)
            .set("Authorization", &format!("Bearer {}", tok))
            .timeout(Duration::from_secs(2))
            .call()
            .map(|r| r.status() == 200)
            .unwrap_or(false)
    }

    fn fetch_loopback_token(&self) -> Result<String, String> {
        let url = format!("{}/desktop", self.base_url);
        let resp = self
            .agent
            .get(&url)
            .timeout(Duration::from_secs(2))
            .call()
            .map_err(|e| format!("Gateway no disponible: {}", e))?;
        let html = resp
            .into_string()
            .map_err(|e| format!("Respuesta inválida del gateway: {}", e))?;
        extract_meta_token(&html).ok_or_else(|| "Token local no encontrado en /desktop.".to_string())
    }

    fn try_start_wsl_service(&self) {
        #[cfg(target_os = "windows")]
        {
            const CREATE_NO_WINDOW: u32 = 0x08000000;
            let _ = std::process::Command::new("wsl.exe")
                .args(["bash", "-lc", "systemctl --user start matt-local.service"])
                .creation_flags(CREATE_NO_WINDOW)
                .status();
        }
    }

    pub fn request_json(&self, method: &str, path: &str, body: Option<Value>) -> Result<Value, String> {
        let tok = self.ensure_connected()?;
        let clean_path = if path.starts_with('/') {
            path.to_string()
        } else {
            format!("/{}", path)
        };
        let url = format!("{}{}", self.base_url, clean_path);
        let req = match method.to_ascii_uppercase().as_str() {
            "POST" => self.agent.post(&url),
            "DELETE" => self.agent.delete(&url),
            "PUT" => self.agent.put(&url),
            _ => self.agent.get(&url),
        }
        .set("Authorization", &format!("Bearer {}", tok));

        let result = if let Some(payload) = body {
            req.set("Content-Type", "application/json")
                .send_json(payload)
        } else {
            req.call()
        };

        match result {
            Ok(resp) => {
                let text = resp.into_string().unwrap_or_default();
                if text.trim().is_empty() {
                    Ok(json!({ "ok": true }))
                } else {
                    serde_json::from_str(&text).map_err(|e| format!("JSON inválido: {}", e))
                }
            }
            Err(ureq::Error::Status(code, resp)) => {
                if code == 401 {
                    if let Ok(mut g) = self.token.lock() {
                        *g = None;
                    }
                }
                let txt = resp.into_string().unwrap_or_default();
                if let Ok(v) = serde_json::from_str::<Value>(&txt) {
                    if let Some(msg) = v.get("error").and_then(|e| e.as_str()) {
                        return Err(msg.to_string());
                    }
                }
                Err(format!("Error HTTP {}", code))
            }
            Err(ureq::Error::Transport(t)) => Err(format!("Sin conexión con el servicio: {}", t)),
        }
    }

    pub fn transcribe_wav(&self, wav_bytes: &[u8]) -> Result<String, String> {
        let tok = self.ensure_connected()?;
        let url = format!("{}/v1/transcribe", self.base_url);
        let resp = self
            .agent
            .post(&url)
            .set("Authorization", &format!("Bearer {}", tok))
            .set("Content-Type", "audio/wav")
            .timeout(Duration::from_secs(95))
            .send_bytes(wav_bytes)
            .map_err(|e| match e {
                ureq::Error::Status(code, r) => {
                    let txt = r.into_string().unwrap_or_default();
                    serde_json::from_str::<Value>(&txt)
                        .ok()
                        .and_then(|v| v.get("error").and_then(|m| m.as_str()).map(|s| s.to_string()))
                        .unwrap_or_else(|| format!("Error transcribiendo (HTTP {})", code))
                }
                ureq::Error::Transport(t) => format!("Error de conexión al transcribir: {}", t),
            })?;
        let data: Value = resp
            .into_json()
            .map_err(|e| format!("Respuesta STT inválida: {}", e))?;
        Ok(data
            .get("text")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_string())
    }

    pub fn upload_attachment(&self, filename: &str, bytes: &[u8]) -> Result<Value, String> {
        let tok = self.ensure_connected()?;
        let url = format!("{}/v1/local/attach", self.base_url);
        let resp = self
            .agent
            .post(&url)
            .set("Authorization", &format!("Bearer {}", tok))
            .set("Content-Type", "application/octet-stream")
            .set("X-Filename", filename)
            .timeout(Duration::from_secs(60))
            .send_bytes(bytes)
            .map_err(|e| match e {
                ureq::Error::Status(code, r) => {
                    let txt = r.into_string().unwrap_or_default();
                    serde_json::from_str::<Value>(&txt)
                        .ok()
                        .and_then(|v| v.get("error").and_then(|m| m.as_str()).map(|s| s.to_string()))
                        .unwrap_or_else(|| format!("Error subiendo adjunto (HTTP {})", code))
                }
                ureq::Error::Transport(t) => format!("Error de conexión subiendo adjunto: {}", t),
            })?;
        resp.into_json()
            .map_err(|e| format!("Respuesta inválida al subir adjunto: {}", e))
    }

    pub fn fetch_speak_wav(&self, text: &str, persona: &str, language: &str) -> Result<Vec<u8>, String> {
        let tok = self.ensure_connected()?;
        let url = format!("{}/v1/speak", self.base_url);
        let clipped: String = text.chars().take(600).collect();
        let resp = self
            .agent
            .post(&url)
            .set("Authorization", &format!("Bearer {}", tok))
            .set("Content-Type", "application/json")
            .timeout(Duration::from_secs(30))
            .send_json(json!({
                "text": clipped,
                "persona": persona,
                "language": language,
            }))
            .map_err(|e| format!("Voz local no disponible: {}", e))?;
        let mut bytes = Vec::with_capacity(65536);
        std::io::Read::read_to_end(&mut resp.into_reader(), &mut bytes)
            .map_err(|e| format!("Error leyendo audio TTS: {}", e))?;
        Ok(bytes)
    }
}

fn extract_meta_token(html: &str) -> Option<String> {
    let marker = r#"<meta name="matt-token" content=""#;
    let start = html.find(marker)? + marker.len();
    let rest = &html[start..];
    let end = rest.find('"')?;
    let tok = rest[..end].trim();
    if tok.len() >= 16 {
        Some(tok.to_string())
    } else {
        None
    }
}

/// Long-lived SSE watcher that mirrors live gateway events to both windows and triggers native Windows toasts.
pub fn spawn_sse_watcher(app: AppHandle, client: GatewayClient) {
    std::thread::Builder::new()
        .name("matt-sse-watcher".into())
        .spawn(move || {
            let stream_agent = ureq::AgentBuilder::new()
                .timeout_connect(Duration::from_secs(4))
                .build();
            loop {
                let tok = match client.ensure_connected() {
                    Ok(t) => t,
                    Err(_) => {
                        let _ = app.emit("matt-conn", json!({ "online": false }));
                        std::thread::sleep(Duration::from_secs(3));
                        continue;
                    }
                };
                let url = format!("{}/v1/events", client.base_url());
                let resp = match stream_agent
                    .get(&url)
                    .set("Authorization", &format!("Bearer {}", tok))
                    .call()
                {
                    Ok(r) => r,
                    Err(_) => {
                        let _ = app.emit("matt-conn", json!({ "online": false }));
                        std::thread::sleep(Duration::from_secs(2));
                        continue;
                    }
                };
                let _ = app.emit("matt-conn", json!({ "online": true }));
                let reader = BufReader::new(resp.into_reader());
                let mut event_name = String::new();
                let mut data_buf = String::new();
                for line_res in reader.lines() {
                    let line = match line_res {
                        Ok(l) => l,
                        Err(_) => break,
                    };
                    if line.is_empty() {
                        if !event_name.is_empty() && !data_buf.is_empty() {
                            if let Ok(parsed) = serde_json::from_str::<Value>(&data_buf) {
                                let _ = app.emit(
                                    "matt-sse",
                                    json!({ "event": event_name, "data": parsed }),
                                );
                                maybe_notify_completion(&app, &event_name, &parsed);
                            }
                        }
                        event_name.clear();
                        data_buf.clear();
                    } else if let Some(ev) = line.strip_prefix("event:") {
                        event_name = ev.trim().to_string();
                    } else if let Some(d) = line.strip_prefix("data:") {
                        if !data_buf.is_empty() {
                            data_buf.push('\n');
                        }
                        data_buf.push_str(d.trim());
                    }
                }
                let _ = app.emit("matt-conn", json!({ "online": false }));
                std::thread::sleep(Duration::from_secs(2));
            }
        })
        .ok();
}

fn maybe_notify_completion(app: &AppHandle, event_name: &str, data: &Value) {
    if event_name != "job" {
        return;
    }
    let status = data.get("status").and_then(|v| v.as_str()).unwrap_or("");
    if status != "completed" {
        return;
    }
    let main_focused = app
        .get_webview_window("main")
        .and_then(|w| w.is_focused().ok())
        .unwrap_or(false);
    if main_focused {
        return;
    }
    let _ = app
        .notification()
        .builder()
        .title("M.A.T.T.")
        .body("Una conversación en curso ha terminado.")
        .show();
}
