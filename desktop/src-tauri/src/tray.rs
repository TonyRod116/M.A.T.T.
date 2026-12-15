use crate::gateway::GatewayClient;
use crate::hud;
use serde_json::json;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter};

pub fn setup_tray(app: &AppHandle, gateway: GatewayClient, on_voice: impl Fn(&AppHandle) + Send + Sync + 'static) -> tauri::Result<()> {
    let speak_item = MenuItem::with_id(app, "tray_speak", "Hablar con M.A.T.T. (Alt+Space)", true, None::<&str>)?;
    let open_item = MenuItem::with_id(app, "tray_open", "Abrir cabina", true, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let vram_sierra = MenuItem::with_id(app, "vram_sierra", "VRAM: Sierra-safe (4 GB libres)", true, None::<&str>)?;
    let vram_balanced = MenuItem::with_id(app, "vram_balanced", "VRAM: Balanced GPU", true, None::<&str>)?;
    let vram_studio = MenuItem::with_id(app, "vram_studio", "VRAM: Studio Max", true, None::<&str>)?;
    let vram_unload = MenuItem::with_id(app, "vram_unload", "Liberar VRAM ahora (0 MiB)", true, None::<&str>)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let quit_item = MenuItem::with_id(app, "tray_quit", "Salir de M.A.T.T.", true, None::<&str>)?;

    let menu = Menu::with_items(
        app,
        &[
            &speak_item,
            &open_item,
            &sep1,
            &vram_sierra,
            &vram_balanced,
            &vram_studio,
            &vram_unload,
            &sep2,
            &quit_item,
        ],
    )?;

    let icon = tauri::image::Image::from_bytes(include_bytes!("../../icons/32x32.png"))?;

    TrayIconBuilder::with_id("matt-tray")
        .icon(icon)
        .tooltip("M.A.T.T. — Alt+Space para hablar")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                hud::show_cockpit(tray.app_handle());
            }
        })
        .on_menu_event(move |app, event| {
            let id = event.id().as_ref();
            match id {
                "tray_speak" => on_voice(app),
                "tray_open" => hud::show_cockpit(app),
                "vram_sierra" | "vram_balanced" | "vram_studio" => {
                    let mode = match id {
                        "vram_balanced" => "balanced_gpu",
                        "vram_studio" => "studio_max",
                        _ => "sierra_safe",
                    };
                    let gw = gateway.clone();
                    let app_h = app.clone();
                    std::thread::spawn(move || {
                        let _ = gw.request_json("POST", "/v1/vram/mode", Some(json!({ "mode": mode })));
                        let _ = app_h.emit("matt-sse", json!({ "event": "system", "data": {} }));
                    });
                }
                "vram_unload" => {
                    let gw = gateway.clone();
                    let app_h = app.clone();
                    std::thread::spawn(move || {
                        let _ = gw.request_json("POST", "/v1/voice/unload", None);
                        let _ = app_h.emit("matt-sse", json!({ "event": "system", "data": {} }));
                    });
                }
                "tray_quit" => app.exit(0),
                _ => {}
            }
        })
        .build(app)?;
    Ok(())
}
