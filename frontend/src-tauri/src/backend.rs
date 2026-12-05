use std::{
    io::{Read, Write},
    net::TcpStream,
    sync::{
        atomic::{AtomicBool, AtomicU16, AtomicU32, Ordering},
        Arc,
    },
    time::Duration,
};

use rand::RngCore;
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter};
use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};
use tokio::sync::{Mutex, Notify, RwLock};

const START_TIMEOUT: Duration = Duration::from_secs(45);
const SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(10);

#[derive(Clone, Debug, Serialize)]
pub struct Bootstrap {
    pub http_base: String,
    pub ws_base: String,
    pub token: String,
}

#[derive(Debug, Deserialize)]
struct Listening {
    port: u16,
}

pub struct BackendManager {
    token: String,
    bootstrap: RwLock<Option<Bootstrap>>,
    failure: RwLock<Option<String>>,
    child: Mutex<Option<CommandChild>>,
    notify: Notify,
    stopping: AtomicBool,
    restarts: AtomicU32,
    port: AtomicU16,
}

impl BackendManager {
    pub fn new() -> Self {
        let mut bytes = [0_u8; 32];
        rand::rng().fill_bytes(&mut bytes);
        Self {
            token: hex::encode(bytes),
            bootstrap: RwLock::new(None),
            failure: RwLock::new(None),
            child: Mutex::new(None),
            notify: Notify::new(),
            stopping: AtomicBool::new(false),
            restarts: AtomicU32::new(0),
            port: AtomicU16::new(0),
        }
    }

    pub fn start(self: &Arc<Self>, app: AppHandle) {
        let manager = Arc::clone(self);
        tauri::async_runtime::spawn(async move { manager.launch(app).await });
    }

    async fn launch(self: Arc<Self>, app: AppHandle) {
        let mut child_slot = self.child.lock().await;
        if child_slot.is_some() {
            return;
        }
        *self.failure.write().await = None;
        let origin = if cfg!(debug_assertions) {
            "http://localhost:6600"
        } else {
            "tauri://localhost"
        };
        let command = match app.shell().sidecar("maestro-backend") {
            Ok(command) => command,
            Err(error) => {
                self.fail(format!("Não foi possível localizar o backend: {error}"))
                    .await;
                return;
            }
        };
        let previous_port = self.port.load(Ordering::SeqCst);
        let mut args = vec![
            "serve".to_owned(),
            "--origin".to_owned(),
            origin.to_owned(),
            "--watch-parent".to_owned(),
        ];
        if previous_port != 0 {
            args.extend(["--port".to_owned(), previous_port.to_string()]);
        }
        let (mut events, child) = match command
            .args(args)
            .env("MAESTRO_DESKTOP_TOKEN", self.token.clone())
            .spawn()
        {
            Ok(process) => process,
            Err(error) => {
                self.fail(format!("Não foi possível iniciar o backend: {error}"))
                    .await;
                return;
            }
        };
        *child_slot = Some(child);
        drop(child_slot);

        let mut exit_description = None;
        while let Some(event) = events.recv().await {
            match event {
                CommandEvent::Stdout(bytes) => {
                    let line = String::from_utf8_lossy(&bytes);
                    if self.bootstrap.read().await.is_some() {
                        continue;
                    }
                    match listening_port(line.trim()) {
                        Ok(port) => {
                            self.port.store(port, Ordering::SeqCst);
                            if let Err(error) = wait_until_ready(port, &self.token).await {
                                self.fail(error).await;
                                break;
                            }
                            *self.bootstrap.write().await = Some(Bootstrap {
                                http_base: format!("http://127.0.0.1:{port}"),
                                ws_base: format!("ws://127.0.0.1:{port}"),
                                token: self.token.clone(),
                            });
                            let _ = app.emit("backend-status", "ready");
                            self.notify.notify_waiters();
                        }
                        Err(error) => {
                            self.fail(error).await;
                            break;
                        }
                    }
                }
                CommandEvent::Stderr(bytes) => {
                    eprint!("{}", String::from_utf8_lossy(&bytes));
                }
                CommandEvent::Terminated(status) => {
                    exit_description =
                        Some(format!("O backend encerrou com código {:?}.", status.code));
                    break;
                }
                CommandEvent::Error(error) => {
                    self.fail(format!("Erro no processo do backend: {error}"))
                        .await;
                    break;
                }
                _ => {}
            }
        }
        self.child.lock().await.take();
        if self.bootstrap.read().await.is_some() {
            *self.bootstrap.write().await = None;
            let _ = app.emit("backend-status", "stopped");
            self.notify.notify_waiters();
        }
        if let Some(description) = exit_description {
            if self.stopping.load(Ordering::SeqCst) {
                return;
            }
            let attempt = self.restarts.fetch_add(1, Ordering::SeqCst);
            let Some(delay) = restart_delay(attempt) else {
                self.fail(format!("{description} Limite de três reinícios atingido."))
                    .await;
                return;
            };
            let _ = app.emit("backend-status", "restarting");
            let manager = Arc::clone(&self);
            tauri::async_runtime::spawn(async move {
                tokio::time::sleep(delay).await;
                if !manager.stopping.load(Ordering::SeqCst) {
                    manager.start(app);
                }
            });
        }
    }

    pub fn prepare_restart(&self) {
        self.stopping.store(false, Ordering::SeqCst);
        self.restarts.store(0, Ordering::SeqCst);
    }

    async fn fail(&self, message: String) {
        *self.failure.write().await = Some(message);
        self.notify.notify_waiters();
    }

    pub async fn bootstrap(&self) -> Result<Bootstrap, String> {
        let deadline = tokio::time::Instant::now() + START_TIMEOUT;
        loop {
            let notified = self.notify.notified();
            if let Some(bootstrap) = self.bootstrap.read().await.clone() {
                return Ok(bootstrap);
            }
            if let Some(error) = self.failure.read().await.clone() {
                return Err(error);
            }
            let now = tokio::time::Instant::now();
            if now >= deadline {
                return Err("O backend não respondeu dentro do tempo esperado.".into());
            }
            if tokio::time::timeout_at(deadline, notified).await.is_err() {
                return Err("O backend não respondeu dentro do tempo esperado.".into());
            }
        }
    }

    pub async fn shutdown(&self) {
        self.stopping.store(true, Ordering::SeqCst);
        let child = self.child.lock().await.take();
        if let Some(child) = child {
            let pid = child.pid() as i32;
            unsafe {
                libc::kill(pid, libc::SIGTERM);
            }
            let deadline = std::time::Instant::now() + SHUTDOWN_TIMEOUT;
            while std::time::Instant::now() < deadline {
                if unsafe { libc::kill(pid, 0) } != 0 {
                    return;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
            let _ = child.kill();
        }
    }
}

fn restart_delay(attempt: u32) -> Option<Duration> {
    match attempt {
        0 => Some(Duration::from_secs(1)),
        1 => Some(Duration::from_secs(2)),
        2 => Some(Duration::from_secs(4)),
        _ => None,
    }
}

async fn wait_until_ready(port: u16, token: &str) -> Result<(), String> {
    let deadline = tokio::time::Instant::now() + START_TIMEOUT;
    loop {
        let request_token = token.to_owned();
        if let Ok(Ok(true)) =
            tauri::async_runtime::spawn_blocking(move || health_once(port, &request_token)).await
        {
            return Ok(());
        }
        if tokio::time::Instant::now() >= deadline {
            return Err("O backend não ficou pronto dentro do tempo esperado.".into());
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
}

fn health_once(port: u16, token: &str) -> std::io::Result<bool> {
    let address = format!("127.0.0.1:{port}");
    let mut stream = TcpStream::connect(&address)?;
    stream.set_read_timeout(Some(Duration::from_secs(1)))?;
    stream.set_write_timeout(Some(Duration::from_secs(1)))?;
    write!(
        stream,
        "GET /api/health HTTP/1.1\r\nHost: {address}\r\nX-Maestro: 1\r\nAuthorization: Bearer {token}\r\nConnection: close\r\n\r\n"
    )?;
    let mut response = String::new();
    stream.take(4096).read_to_string(&mut response)?;
    Ok(response.starts_with("HTTP/1.1 200") || response.starts_with("HTTP/1.0 200"))
}

fn listening_port(line: &str) -> Result<u16, String> {
    let listening: Listening = serde_json::from_str(line)
        .map_err(|_| format!("Resposta inválida do backend durante a inicialização: {line}"))?;
    if listening.port == 0 {
        return Err("O backend anunciou uma porta inválida.".into());
    }
    Ok(listening.port)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_has_256_bits() {
        let manager = BackendManager::new();
        assert_eq!(manager.token.len(), 64);
        assert!(manager
            .token
            .chars()
            .all(|character| character.is_ascii_hexdigit()));
    }

    #[test]
    fn parses_dynamic_listening_port() {
        assert_eq!(
            listening_port("{\"type\":\"listening\",\"port\":41234}"),
            Ok(41234)
        );
        assert!(listening_port("not-json").is_err());
        assert!(listening_port("{\"type\":\"listening\",\"port\":0}").is_err());
    }

    #[test]
    fn restart_backoff_has_a_limit() {
        assert_eq!(restart_delay(0), Some(Duration::from_secs(1)));
        assert_eq!(restart_delay(1), Some(Duration::from_secs(2)));
        assert_eq!(restart_delay(2), Some(Duration::from_secs(4)));
        assert_eq!(restart_delay(3), None);
    }

    #[test]
    fn health_sends_authenticated_loopback_request() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut request = Vec::new();
            let mut buffer = [0_u8; 1024];
            loop {
                let size = stream.read(&mut buffer).unwrap();
                request.extend_from_slice(&buffer[..size]);
                if request.ends_with(b"\r\n\r\n") || size == 0 {
                    break;
                }
            }
            let request = String::from_utf8_lossy(&request);
            assert!(request.starts_with("GET /api/health HTTP/1.1\r\n"));
            assert!(request.contains("X-Maestro: 1\r\n"));
            assert!(request.contains("Authorization: Bearer test-token\r\n"));
            stream
                .write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                .unwrap();
        });
        assert_eq!(health_once(port, "test-token").unwrap(), true);
        server.join().unwrap();
    }
}
