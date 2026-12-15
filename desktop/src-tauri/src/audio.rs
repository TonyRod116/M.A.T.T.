use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use rodio::{Decoder, OutputStream, Sink};
use serde::Serialize;
use std::io::Cursor;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};

#[derive(Clone, Serialize)]
pub struct AudioLevelPayload {
    pub energy: f32,
    pub phase: &'static str,
}

#[derive(Clone, Copy)]
pub enum ChimeKind {
    Open,
    Send,
}

enum PlaybackCmd {
    PlayWav { gen: u64, bytes: Vec<u8>, on_done: Option<Box<dyn FnOnce() + Send>> },
    PlayChime(ChimeKind),
    Stop,
}

pub struct VoiceEngine {
    muted: AtomicBool,
    listening: Arc<AtomicBool>,
    speaking: Arc<AtomicBool>,
    speech_gen: Arc<AtomicU64>,
    capture_stop: Mutex<Option<mpsc::Sender<CaptureControl>>>,
    playback_tx: mpsc::Sender<PlaybackCmd>,
}

enum CaptureControl {
    Finish,
    Cancel,
}

impl VoiceEngine {
    pub fn new(app: AppHandle) -> Self {
        let speaking = Arc::new(AtomicBool::new(false));
        let speech_gen = Arc::new(AtomicU64::new(0));
        let (tx, rx) = mpsc::channel::<PlaybackCmd>();

        let speaking_bg = speaking.clone();
        let gen_bg = speech_gen.clone();
        let app_bg = app.clone();
        std::thread::Builder::new()
            .name("matt-audio-playback".into())
            .spawn(move || playback_loop(rx, app_bg, speaking_bg, gen_bg))
            .ok();

        Self {
            muted: AtomicBool::new(false),
            listening: Arc::new(AtomicBool::new(false)),
            speaking,
            speech_gen,
            capture_stop: Mutex::new(None),
            playback_tx: tx,
        }
    }

    pub fn is_listening(&self) -> bool {
        self.listening.load(Ordering::SeqCst)
    }

    pub fn is_speaking(&self) -> bool {
        self.speaking.load(Ordering::SeqCst)
    }

    pub fn is_muted(&self) -> bool {
        self.muted.load(Ordering::SeqCst)
    }

    pub fn set_muted(&self, muted: bool) {
        self.muted.store(muted, Ordering::SeqCst);
        if muted {
            self.stop_speech();
        }
    }

    pub fn current_speech_gen(&self) -> u64 {
        self.speech_gen.load(Ordering::SeqCst)
    }

    pub fn play_chime(&self, kind: ChimeKind) {
        if !self.is_muted() {
            let _ = self.playback_tx.send(PlaybackCmd::PlayChime(kind));
        }
    }

    /// Strictly aborts any active speech and advances the generation token (single-voice mutex).
    pub fn stop_speech(&self) -> u64 {
        let next = self.speech_gen.fetch_add(1, Ordering::SeqCst) + 1;
        let _ = self.playback_tx.send(PlaybackCmd::Stop);
        self.speaking.store(false, Ordering::SeqCst);
        next
    }

    pub fn play_wav_checked<F>(&self, expected_gen: u64, wav_bytes: Vec<u8>, on_done: F)
    where
        F: FnOnce() + Send + 'static,
    {
        if self.is_muted() || self.speech_gen.load(Ordering::SeqCst) != expected_gen {
            return;
        }
        let _ = self.playback_tx.send(PlaybackCmd::PlayWav {
            gen: expected_gen,
            bytes: wav_bytes,
            on_done: Some(Box::new(on_done)),
        });
    }

    /// Start native WASAPI microphone capture with adaptive end-of-speech VAD.
    pub fn start_capture<F>(&self, app: AppHandle, on_complete: F) -> Result<(), String>
    where
        F: FnOnce(Option<Vec<u8>>) + Send + 'static,
    {
        if self.listening.swap(true, Ordering::SeqCst) {
            return Err("Ya hay una grabación activa.".to_string());
        }
        self.stop_speech();
        self.play_chime(ChimeKind::Open);

        let (ctrl_tx, ctrl_rx) = mpsc::channel::<CaptureControl>();
        if let Ok(mut guard) = self.capture_stop.lock() {
            *guard = Some(ctrl_tx.clone());
        }

        let listening_flag = self.listening.clone();
        std::thread::Builder::new()
            .name("matt-audio-capture".into())
            .spawn(move || {
                let result = run_wasapi_capture(&app, ctrl_tx, ctrl_rx);
                listening_flag.store(false, Ordering::SeqCst);
                let _ = app.emit(
                    "hud-audio",
                    AudioLevelPayload {
                        energy: 0.0,
                        phase: "idle",
                    },
                );
                on_complete(result);
            })
            .map_err(|e| {
                self.listening.store(false, Ordering::SeqCst);
                format!("No se pudo iniciar el hilo de micrófono: {}", e)
            })?;
        Ok(())
    }

    pub fn finish_capture(&self) {
        if let Ok(mut guard) = self.capture_stop.lock() {
            if let Some(tx) = guard.take() {
                let _ = tx.send(CaptureControl::Finish);
            }
        }
    }

    pub fn cancel_capture(&self) {
        if let Ok(mut guard) = self.capture_stop.lock() {
            if let Some(tx) = guard.take() {
                let _ = tx.send(CaptureControl::Cancel);
            }
        }
    }
}

fn run_wasapi_capture(
    app: &AppHandle,
    ctrl_tx: mpsc::Sender<CaptureControl>,
    ctrl_rx: mpsc::Receiver<CaptureControl>,
) -> Option<Vec<u8>> {
    let host = cpal::default_host();
    let device = match host.default_input_device() {
        Some(d) => d,
        None => {
            let _ = app.emit("hud-error", "No se encontró ningún micrófono disponible.");
            return None;
        }
    };
    let config = match device.default_input_config() {
        Ok(c) => c,
        Err(e) => {
            let _ = app.emit("hud-error", format!("Configuración de micrófono fallida: {}", e));
            return None;
        }
    };
    let sample_rate = config.sample_rate().0;
    let channels = config.channels() as usize;
    let samples = Arc::new(Mutex::new(Vec::<f32>::with_capacity(sample_rate as usize * 10)));

    let vad_state = Arc::new(Mutex::new(VadTracker::new()));
    let samples_cb = samples.clone();
    let vad_cb = vad_state.clone();
    let app_cb = app.clone();
    let tx_cb = ctrl_tx.clone();

    let push_mono = move |mono: &[f32]| {
        if mono.is_empty() {
            return;
        }
        if let Ok(mut buf) = samples_cb.lock() {
            buf.extend_from_slice(mono);
        }
        let mut peak = 0.0f32;
        let mut sum = 0.0f32;
        for &s in mono {
            let a = s.abs();
            if a > peak {
                peak = a;
            }
            sum += s * s;
        }
        let rms = (sum / mono.len() as f32).sqrt();
        let frame_ms = (mono.len() as f32 / sample_rate as f32) * 1000.0;
        let energy = (peak * 0.65 + rms * 4.5).powf(0.72).clamp(0.0, 1.0);

        if let Ok(mut vad) = vad_cb.lock() {
            if vad.stopped {
                return;
            }
            let action = vad.update(rms, frame_ms);
            if vad.last_emit.elapsed() >= Duration::from_millis(28) {
                vad.last_emit = Instant::now();
                let phase = if vad.pausing_cue {
                    "pausing"
                } else if vad.speech_detected {
                    "speaking"
                } else {
                    "listening"
                };
                let _ = app_cb.emit("hud-audio", AudioLevelPayload { energy, phase });
            }
            match action {
                VadAction::Continue => {}
                VadAction::AutoFinish => {
                    vad.stopped = true;
                    let _ = tx_cb.send(CaptureControl::Finish);
                }
                VadAction::AutoCancel => {
                    vad.stopped = true;
                    let _ = tx_cb.send(CaptureControl::Cancel);
                }
            }
        }
    };

    let err_fn = |err| log::warn!("cpal input stream error: {}", err);
    let stream_res = match config.sample_format() {
        cpal::SampleFormat::F32 => {
            let cb = push_mono;
            device.build_input_stream(
                &config.into(),
                move |data: &[f32], _| {
                    let mono = downmix_f32(data, channels);
                    cb(&mono);
                },
                err_fn,
                None,
            )
        }
        cpal::SampleFormat::I16 => {
            let cb = push_mono;
            device.build_input_stream(
                &config.into(),
                move |data: &[i16], _| {
                    let mono = downmix_i16(data, channels);
                    cb(&mono);
                },
                err_fn,
                None,
            )
        }
        cpal::SampleFormat::U16 => {
            let cb = push_mono;
            device.build_input_stream(
                &config.into(),
                move |data: &[u16], _| {
                    let mono = downmix_u16(data, channels);
                    cb(&mono);
                },
                err_fn,
                None,
            )
        }
        _ => {
            let _ = app.emit("hud-error", "Formato de audio de micrófono no soportado.");
            return None;
        }
    };

    let stream = match stream_res {
        Ok(s) => s,
        Err(e) => {
            let _ = app.emit("hud-error", format!("No se pudo abrir el micrófono: {}", e));
            return None;
        }
    };
    if let Err(e) = stream.play() {
        let _ = app.emit("hud-error", format!("No se pudo iniciar la captura: {}", e));
        return None;
    }

    let decision = ctrl_rx
        .recv_timeout(Duration::from_secs(46))
        .unwrap_or(CaptureControl::Finish);
    drop(stream);

    match decision {
        CaptureControl::Cancel => None,
        CaptureControl::Finish => {
            let raw = samples.lock().ok()?.clone();
            if raw.len() < (sample_rate as usize / 6) {
                return None;
            }
            Some(encode_wav_16k(&raw, sample_rate))
        }
    }
}

struct VadTracker {
    elapsed_ms: f32,
    noise_floor: f32,
    noise_sum: f32,
    noise_frames: u32,
    speech_streak_ms: f32,
    speech_detected: bool,
    speech_ms: f32,
    silence_ms: f32,
    pausing_cue: bool,
    stopped: bool,
    last_emit: Instant,
}

enum VadAction {
    Continue,
    AutoFinish,
    AutoCancel,
}

impl VadTracker {
    fn new() -> Self {
        Self {
            elapsed_ms: 0.0,
            noise_floor: 0.008,
            noise_sum: 0.0,
            noise_frames: 0,
            speech_streak_ms: 0.0,
            speech_detected: false,
            speech_ms: 0.0,
            silence_ms: 0.0,
            pausing_cue: false,
            stopped: false,
            last_emit: Instant::now(),
        }
    }

    fn update(&mut self, rms: f32, frame_ms: f32) -> VadAction {
        self.elapsed_ms += frame_ms;
        if self.elapsed_ms <= 260.0 {
            self.noise_sum += rms;
            self.noise_frames += 1;
            self.noise_floor = (self.noise_sum / self.noise_frames as f32).clamp(0.004, 0.035);
            return VadAction::Continue;
        }
        let start_thresh = (self.noise_floor * 2.8).max(0.014);
        let hold_thresh = (self.noise_floor * 2.1).max(0.011);
        let active_thresh = if self.speech_detected { hold_thresh } else { start_thresh };

        if rms >= active_thresh {
            self.speech_streak_ms += frame_ms;
            self.silence_ms = 0.0;
            self.pausing_cue = false;
            if !self.speech_detected && self.speech_streak_ms >= 90.0 {
                self.speech_detected = true;
            }
            if self.speech_detected {
                self.speech_ms += frame_ms;
            }
        } else {
            self.speech_streak_ms = 0.0;
            self.noise_floor = (self.noise_floor * 0.96 + rms * 0.04).clamp(0.004, 0.035);
            if self.speech_detected {
                self.silence_ms += frame_ms;
                let pause_target = if self.speech_ms >= 1100.0 { 1150.0 } else { 1550.0 };
                if self.silence_ms >= 450.0 {
                    self.pausing_cue = true;
                }
                if self.silence_ms >= pause_target {
                    return VadAction::AutoFinish;
                }
            } else if self.elapsed_ms >= 7500.0 {
                return VadAction::AutoCancel;
            }
        }
        if self.elapsed_ms >= 45_000.0 {
            return VadAction::AutoFinish;
        }
        VadAction::Continue
    }
}

fn downmix_f32(data: &[f32], channels: usize) -> Vec<f32> {
    if channels <= 1 {
        return data.to_vec();
    }
    let mut out = Vec::with_capacity(data.len() / channels);
    for frame in data.chunks_exact(channels) {
        let sum: f32 = frame.iter().copied().sum();
        out.push(sum / channels as f32);
    }
    out
}

fn downmix_i16(data: &[i16], channels: usize) -> Vec<f32> {
    let ch = channels.max(1);
    let mut out = Vec::with_capacity(data.len() / ch);
    for frame in data.chunks_exact(ch) {
        let sum: f32 = frame.iter().map(|&s| s as f32 / 32768.0).sum();
        out.push(sum / ch as f32);
    }
    out
}

fn downmix_u16(data: &[u16], channels: usize) -> Vec<f32> {
    let ch = channels.max(1);
    let mut out = Vec::with_capacity(data.len() / ch);
    for frame in data.chunks_exact(ch) {
        let sum: f32 = frame.iter().map(|&s| (s as f32 - 32768.0) / 32768.0).sum();
        out.push(sum / ch as f32);
    }
    out
}

pub fn encode_wav_16k(mono: &[f32], source_rate: u32) -> Vec<u8> {
    let target_rate: u32 = 16_000;
    let out_len = ((mono.len() as u64 * target_rate as u64) / source_rate.max(1) as u64).max(1) as usize;
    let data_bytes = (out_len * 2) as u32;
    let mut buf = Vec::with_capacity(44 + data_bytes as usize);
    buf.extend_from_slice(b"RIFF");
    buf.extend_from_slice(&(36 + data_bytes).to_le_bytes());
    buf.extend_from_slice(b"WAVE");
    buf.extend_from_slice(b"fmt ");
    buf.extend_from_slice(&16u32.to_le_bytes());
    buf.extend_from_slice(&1u16.to_le_bytes());
    buf.extend_from_slice(&1u16.to_le_bytes());
    buf.extend_from_slice(&target_rate.to_le_bytes());
    buf.extend_from_slice(&(target_rate * 2).to_le_bytes());
    buf.extend_from_slice(&2u16.to_le_bytes());
    buf.extend_from_slice(&16u16.to_le_bytes());
    buf.extend_from_slice(b"data");
    buf.extend_from_slice(&data_bytes.to_le_bytes());

    let ratio = source_rate as f64 / target_rate as f64;
    for i in 0..out_len {
        let idx = ((i as f64 * ratio) as usize).min(mono.len() - 1);
        let s = mono[idx].clamp(-1.0, 1.0);
        let sample = if s < 0.0 { (s * 32768.0) as i16 } else { (s * 32767.0) as i16 };
        buf.extend_from_slice(&sample.to_le_bytes());
    }
    buf
}

fn synth_chime_wav(kind: ChimeKind) -> Vec<u8> {
    let sr = 24_000u32;
    let (f0, f1, dur_ms, amp) = match kind {
        ChimeKind::Open => (520.0f32, 780.0f32, 115usize, 0.11f32),
        ChimeKind::Send => (720.0f32, 520.0f32, 80usize, 0.09f32),
    };
    let n = (sr as usize * dur_ms) / 1000;
    let mut samples = Vec::with_capacity(n);
    let mut phase = 0.0f32;
    for i in 0..n {
        let t = i as f32 / n as f32;
        let freq = f0 + (f1 - f0) * t;
        phase += 2.0 * std::f32::consts::PI * freq / sr as f32;
        let env = (t * 8.0).min(1.0) * (1.0 - t).powf(1.4);
        samples.push(phase.sin() * env * amp);
    }
    encode_wav_16k(&samples, sr)
}

fn ensure_sink(holder: &mut Option<(OutputStream, Sink)>) -> Option<&mut Sink> {
    if holder.is_none() {
        if let Ok((stream, handle)) = OutputStream::try_default() {
            if let Ok(sink) = Sink::try_new(&handle) {
                *holder = Some((stream, sink));
            }
        }
    }
    holder.as_mut().map(|(_, s)| s)
}

fn playback_loop(
    rx: mpsc::Receiver<PlaybackCmd>,
    app: AppHandle,
    speaking: Arc<AtomicBool>,
    speech_gen: Arc<AtomicU64>,
) {
    let mut stream_holder: Option<(OutputStream, Sink)> = None;

    let mut pending_done: Option<(u64, Box<dyn FnOnce() + Send>)> = None;

    loop {
        match rx.recv_timeout(Duration::from_millis(60)) {
            Ok(PlaybackCmd::Stop) => {
                if let Some((_, sink)) = stream_holder.as_mut() {
                    sink.stop();
                }
                pending_done = None;
                if speaking.swap(false, Ordering::SeqCst) {
                    let _ = app.emit("hud-speaking", false);
                }
            }
            Ok(PlaybackCmd::PlayChime(kind)) => {
                let wav = synth_chime_wav(kind);
                if let Ok(source) = Decoder::new(Cursor::new(wav)) {
                    if let Some(sink) = ensure_sink(&mut stream_holder) {
                        if sink.empty() {
                            sink.append(source);
                            sink.play();
                        }
                    }
                }
            }
            Ok(PlaybackCmd::PlayWav { gen, bytes, on_done }) => {
                if speech_gen.load(Ordering::SeqCst) != gen {
                    continue;
                }
                if let Ok(source) = Decoder::new(Cursor::new(bytes)) {
                    if let Some(sink) = ensure_sink(&mut stream_holder) {
                        sink.stop();
                        sink.append(source);
                        sink.play();
                        speaking.store(true, Ordering::SeqCst);
                        let _ = app.emit("hud-speaking", true);
                        pending_done = on_done.map(|f| (gen, f));
                    }
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {
                let finished = stream_holder
                    .as_ref()
                    .map(|(_, sink)| sink.empty())
                    .unwrap_or(true);
                if finished && speaking.swap(false, Ordering::SeqCst) {
                    let _ = app.emit("hud-speaking", false);
                    if let Some((gen, cb)) = pending_done.take() {
                        if speech_gen.load(Ordering::SeqCst) == gen {
                            cb();
                        }
                    }
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
    }
}
