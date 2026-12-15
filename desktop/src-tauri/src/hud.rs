use tauri::{AppHandle, Manager, PhysicalPosition, PhysicalSize, WebviewWindow};

const HUD_LOGICAL_W: f64 = 460.0;
const HUD_LOGICAL_H: f64 = 480.0;

/// Apply native Windows 11 dark Acrylic glass translucency to the frameless Cockpit window.
pub fn apply_cockpit_vibrancy(window: &WebviewWindow) {
    #[cfg(target_os = "windows")]
    {
        let _ = window_vibrancy::apply_acrylic(window, Some((7, 10, 15, 232)));
    }
    #[cfg(target_os = "macos")]
    {
        let _ = window_vibrancy::apply_vibrancy(
            window,
            window_vibrancy::NSVisualEffectMaterial::HudWindow,
            None,
            None,
        );
    }
}

/// Configure the floating center HUD window as an always-on-top tool window (out of Alt+Tab/taskbar).
/// Opening uses `SW_SHOWNOACTIVATE` so `Alt+Space` never steals focus from Sierra Chart or VS Code,
/// while deliberately omitting `WS_EX_NOACTIVATE` so clicking "Cerrar" / choices in WebView2 works
/// reliably on the very first click.
pub fn configure_hud_window(window: &WebviewWindow) {
    let _ = window.set_always_on_top(true);
    let _ = window.set_skip_taskbar(true);
    #[cfg(target_os = "windows")]
    {
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            GetWindowLongPtrW, SetWindowLongPtrW, GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
            WS_EX_TOPMOST,
        };
        if let Ok(hwnd) = window.hwnd() {
            unsafe {
                let h = hwnd.0 as *mut std::ffi::c_void;
                let style = GetWindowLongPtrW(h, GWL_EXSTYLE);
                let next = (style & !(WS_EX_NOACTIVATE as isize))
                    | (WS_EX_TOOLWINDOW as isize)
                    | (WS_EX_TOPMOST as isize);
                SetWindowLongPtrW(h, GWL_EXSTYLE, next);
            }
        }
    }
}

/// Capture the active Windows foreground window title (<1ms, 100% local, zero screenshots).
/// Call right before revealing the HUD so M.A.T.T. knows if Tony is in VS Code, Sierra Chart, etc.
pub fn capture_foreground_window_title() -> Option<String> {
    #[cfg(target_os = "windows")]
    {
        use windows_sys::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowTextW};
        let hwnd = unsafe { GetForegroundWindow() };
        if hwnd.is_null() {
            return None;
        }
        let mut buf = [0u16; 256];
        let len = unsafe { GetWindowTextW(hwnd, buf.as_mut_ptr(), buf.len() as i32) };
        if len <= 0 {
            return None;
        }
        let title = String::from_utf16_lossy(&buf[..len as usize])
            .trim()
            .to_string();
        if title.is_empty()
            || title.eq_ignore_ascii_case("M.A.T.T.")
            || title.eq_ignore_ascii_case("M.A.T.T. Visor")
        {
            return None;
        }
        return Some(title);
    }
    #[cfg(not(target_os = "windows"))]
    {
        None
    }
}

/// Place and reveal the floating Visor HUD at the exact center of the monitor where the mouse cursor is.
pub fn show_center_hud(app: &AppHandle) {
    let Some(win) = app.get_webview_window("hud") else {
        return;
    };
    configure_hud_window(&win);
    if let Some((pos, size)) = center_bounds_on_active_monitor(app) {
        let _ = win.set_size(size);
        let _ = win.set_position(pos);
    }
    #[cfg(target_os = "windows")]
    {
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            SetWindowPos, ShowWindow, HWND_TOPMOST, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
            SWP_SHOWWINDOW, SW_SHOWNOACTIVATE,
        };
        if let Ok(hwnd) = win.hwnd() {
            unsafe {
                let h = hwnd.0 as *mut std::ffi::c_void;
                ShowWindow(h, SW_SHOWNOACTIVATE);
                SetWindowPos(
                    h,
                    HWND_TOPMOST,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                );
            }
            return;
        }
    }
    let _ = win.show();
}

pub fn hide_hud(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("hud") {
        // Explicit Win32 SW_HIDE is mandatory because show_center_hud uses SW_SHOWNOACTIVATE
        // directly; tao's cached WindowFlags::VISIBLE stays false so win.hide() alone is a no-op.
        #[cfg(target_os = "windows")]
        {
            use windows_sys::Win32::UI::WindowsAndMessaging::{ShowWindow, SW_HIDE};
            if let Ok(hwnd) = win.hwnd() {
                unsafe {
                    ShowWindow(hwnd.0 as *mut std::ffi::c_void, SW_HIDE);
                }
            }
        }
        let _ = win.hide();
    }
}

pub fn show_cockpit(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

fn center_bounds_on_active_monitor(
    app: &AppHandle,
) -> Option<(PhysicalPosition<i32>, PhysicalSize<u32>)> {
    let monitor = active_cursor_monitor(app)?;
    let scale = monitor.scale_factor();
    let w = (HUD_LOGICAL_W * scale).round() as u32;
    let h = (HUD_LOGICAL_H * scale).round() as u32;
    let mx = monitor.position().x;
    let my = monitor.position().y;
    let mw = monitor.size().width as i32;
    let mh = monitor.size().height as i32;
    let x = mx + (mw - w as i32) / 2;
    let y = my + (mh - h as i32) / 2;
    Some((PhysicalPosition::new(x, y), PhysicalSize::new(w, h)))
}

fn active_cursor_monitor(app: &AppHandle) -> Option<tauri::Monitor> {
    #[cfg(target_os = "windows")]
    {
        use windows_sys::Win32::Foundation::POINT;
        use windows_sys::Win32::UI::WindowsAndMessaging::GetCursorPos;
        let mut pt = POINT { x: 0, y: 0 };
        let ok = unsafe { GetCursorPos(&mut pt) } != 0;
        if ok {
            if let Ok(monitors) = app.available_monitors() {
                for m in monitors {
                    let p = m.position();
                    let s = m.size();
                    if pt.x >= p.x
                        && pt.x < p.x + s.width as i32
                        && pt.y >= p.y
                        && pt.y < p.y + s.height as i32
                    {
                        return Some(m);
                    }
                }
            }
        }
    }
    app.primary_monitor().ok().flatten()
}
