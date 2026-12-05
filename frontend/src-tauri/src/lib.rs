mod backend;
mod performance;

use std::sync::Arc;

use backend::{BackendManager, Bootstrap};
use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const EXTERNAL_DEV_URL: &str = "MAESTRO_DESKTOP_DEV_URL";
const APP_ICON_BYTES: &[u8] = include_bytes!("../icons/icon.png");

fn parse_external_dev_url(value: &str) -> Option<String> {
    let base = value.trim().trim_end_matches('/');
    let port = base
        .strip_prefix("http://localhost:")
        .or_else(|| base.strip_prefix("http://127.0.0.1:"))?;
    let port = port.parse::<u16>().ok()?;
    (port >= 1024).then(|| base.to_owned())
}

fn external_dev_base() -> Option<String> {
    parse_external_dev_url(&std::env::var(EXTERNAL_DEV_URL).ok()?)
}

fn app_icon() -> Result<tauri::image::Image<'static>, String> {
    tauri::image::Image::from_bytes(APP_ICON_BYTES).map_err(|error| error.to_string())
}

fn install_window_icon(window: &WebviewWindow) -> Result<(), String> {
    window
        .set_icon(app_icon()?)
        .map_err(|error| error.to_string())
}

#[tauri::command]
async fn desktop_bootstrap(app: AppHandle) -> Result<Bootstrap, String> {
    if std::env::var_os(EXTERNAL_DEV_URL).is_some() {
        let http_base = external_dev_base().ok_or_else(|| {
            "A URL externa de desenvolvimento precisa usar HTTP loopback.".to_owned()
        })?;
        return Ok(Bootstrap {
            ws_base: http_base.replacen("http://", "ws://", 1),
            http_base,
            token: String::new(),
        });
    }
    app.state::<Arc<BackendManager>>().bootstrap().await
}

#[tauri::command]
async fn desktop_restart_backend(app: AppHandle) -> Result<(), String> {
    if external_dev_base().is_some() {
        return Ok(());
    }
    let manager = app.state::<Arc<BackendManager>>();
    manager.shutdown().await;
    manager.prepare_restart();
    manager.start(app.clone());
    Ok(())
}

#[tauri::command]
fn desktop_ui_ready(window: tauri::WebviewWindow) -> Result<(), String> {
    window.show().map_err(|error| error.to_string())?;
    eprintln!("Interface desktop pronta: {}.", window.label());
    Ok(())
}

#[tauri::command]
fn desktop_open_reader(app: AppHandle, path: String) -> Result<(), String> {
    if !valid_reader_path(&path) {
        return Err("A rota informada não é um leitor interno.".into());
    }
    let label = format!(
        "reader-{}",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(|error| error.to_string())?
            .as_nanos()
    );
    let url = WebviewUrl::App(format!("index.html#{path}").into());
    let window = WebviewWindowBuilder::new(&app, label, url)
        .title("Cláudio Maestro")
        .inner_size(1000.0, 800.0)
        .min_inner_size(360.0, 500.0)
        .build()
        .map_err(|error| error.to_string())?;
    install_window_icon(&window)?;
    performance::install(&window);
    Ok(())
}

fn valid_reader_path(path: &str) -> bool {
    let route = path.split(['?', '#']).next().unwrap_or(path);
    route == "/artefatos"
        || (route.starts_with("/sessions/")
            && (route.ends_with("/ver") || route.ends_with("/arquivo")))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let manager = Arc::new(BackendManager::new());
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Arc::clone(&manager))
        .setup(move |app| {
            let window = app
                .get_webview_window("main")
                .ok_or("Janela principal não encontrada")?;
            install_window_icon(&window)?;
            performance::install(&window);
            if std::env::var_os(EXTERNAL_DEV_URL).is_some() {
                if external_dev_base().is_none() {
                    return Err(
                        "A URL externa de desenvolvimento precisa usar HTTP loopback.".into(),
                    );
                }
                window.show()?;
            } else {
                manager.start(app.handle().clone());
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            desktop_bootstrap,
            desktop_restart_backend,
            desktop_ui_ready,
            desktop_open_reader,
            performance::desktop_perf_metrics,
            performance::desktop_performance_set_enabled,
            performance::desktop_performance_status
        ])
        .build(tauri::generate_context!())
        .expect("erro ao construir o aplicativo Tauri");

    app.run(|app, event| {
        if matches!(event, RunEvent::ExitRequested { .. }) {
            tauri::async_runtime::block_on(app.state::<Arc<BackendManager>>().shutdown());
        }
    });
}

#[cfg(test)]
mod tests {
    use super::valid_reader_path;

    #[test]
    fn application_icon_is_available_for_windows_and_taskbar() {
        let icon = super::app_icon().expect("o ícone do aplicativo deve ser válido");
        assert_eq!((icon.width(), icon.height()), (512, 512));
    }

    #[test]
    fn reader_routes_are_exact_and_local() {
        assert!(valid_reader_path("/sessions/s1/ver?caminho=plano.md"));
        assert!(valid_reader_path("/sessions/s1/arquivo"));
        assert!(valid_reader_path("/artefatos?path=abc"));
        assert!(!valid_reader_path("/sessions/s1/ver-evil"));
        assert!(!valid_reader_path("https://evil.example"));
        assert!(!valid_reader_path("/preferencias"));
    }

    #[test]
    fn external_development_server_is_loopback_http_only() {
        assert_eq!(
            super::parse_external_dev_url("http://localhost:6600/"),
            Some("http://localhost:6600".into())
        );
        assert_eq!(
            super::parse_external_dev_url("http://127.0.0.1:6600"),
            Some("http://127.0.0.1:6600".into())
        );
        assert_eq!(
            super::parse_external_dev_url("https://localhost:6600"),
            None
        );
        assert_eq!(
            super::parse_external_dev_url("http://evil.example:6600"),
            None
        );
        assert_eq!(
            super::parse_external_dev_url("http://localhost:6600/inbox"),
            None
        );
    }
}
