use codex_app_server_protocol::{
    RemoteControlClientsListParams, RemoteControlClientsRevokeParams,
    RemoteControlPairingStartParams,
};
use codex_app_server_transport::{
    OutgoingMessage, QueuedOutgoingMessage, RemoteControlHandle, RemoteControlPolicy,
    RemoteControlStartConfig, RemoteControlStartupMode, TransportEvent, start_remote_control,
};
use codex_http_client::{HttpClientFactory, OutboundProxyPolicy};
use codex_login::{AuthCredentialsStoreMode, AuthKeyringBackendKind, AuthManager, AuthRouteConfig};
use codex_state::{SqliteConfig, StateRuntime};
use codex_utils_absolute_path::AbsolutePathBuf;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    env, fs,
    io::Write,
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};
use tokio::{
    io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
    sync::{Mutex, mpsc},
    task::JoinHandle,
    time::timeout,
};
use tokio_util::sync::CancellationToken;
use uuid::Uuid;

type Result<T> = std::result::Result<T, &'static str>;
type Writers = Arc<Mutex<HashMap<String, mpsc::Sender<QueuedOutgoingMessage>>>>;
const BASE: &str = "https://chatgpt.com/backend-api/";

struct Host {
    name: String,
    dir: PathBuf,
    account_key: String,
    installation_id: String,
    auth: Arc<AuthManager>,
    seen_connected: bool,
    control: RemoteControlHandle,
    stop: CancellationToken,
    task: JoinHandle<()>,
    events: JoinHandle<()>,
    writers: Writers,
}

fn private_dir(path: &Path) -> Result<()> {
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(path)
        .map_err(|_| "state directory")
}

fn installation_id(dir: &Path) -> Result<String> {
    let path = dir.join("installation_id");
    if path.is_symlink() {
        return Err("invalid state");
    }
    match fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&path)
    {
        Ok(mut file) => file
            .write_all(Uuid::new_v4().to_string().as_bytes())
            .map_err(|_| "state write")?,
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
        Err(_) => return Err("state write"),
    }
    let id = fs::read_to_string(path).map_err(|_| "state read")?;
    Uuid::parse_str(&id).map_err(|_| "invalid installation")?;
    Ok(id)
}

fn account_key(auth: &AuthManager) -> Option<String> {
    let current = auth.auth_cached()?;
    if !current.is_chatgpt_auth() {
        return None;
    }
    let account = current.get_account_id()?;
    let hash = format!("{:x}", Sha256::digest(account.as_bytes()));
    Some(hash[..20].to_owned())
}

async fn start(
    host: &str,
    name: &str,
    root: &Path,
    output: mpsc::Sender<Value>,
    mock_port: Option<u16>,
) -> Result<Host> {
    if !root.is_absolute()
        || root.is_symlink()
        || name.is_empty()
        || name.len() > 128
        || name.chars().any(char::is_control)
        || host.is_empty()
        || host.len() > 64
        || !host
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-_".contains(&c))
    {
        return Err("invalid host");
    }
    let home = env::var_os("CODEX_HOME")
        .map(PathBuf::from)
        .or_else(|| env::var_os("HOME").map(|h| PathBuf::from(h).join(".codex")))
        .ok_or("authentication unavailable")?;
    let auth = if mock_port.is_some() {
        codex_login::test_support::auth_manager_from_optional_auth(Some(
            codex_login::CodexAuth::create_dummy_chatgpt_auth_for_testing(),
        ))
    } else {
        AuthManager::shared(
            home,
            false,
            AuthCredentialsStoreMode::File,
            None,
            None,
            AuthKeyringBackendKind::default(),
            AuthRouteConfig::from_http_client_factory(HttpClientFactory::new(
                OutboundProxyPolicy::ReqwestDefault,
            )),
        )
        .await
    };
    let account = auth
        .auth_cached()
        .filter(|a| a.is_chatgpt_auth())
        .and_then(|a| a.get_account_id())
        .ok_or("authentication unavailable")?;
    let account_hash = format!("{:x}", Sha256::digest(account.as_bytes()));
    let account_key = account_hash[..20].to_owned();
    let dir = root.join(account_hash).join(host);
    if dir.is_symlink() || dir.parent().is_some_and(Path::is_symlink) {
        return Err("invalid state");
    }
    private_dir(&dir)?;
    let id = installation_id(&dir)?;
    let sqlite = SqliteConfig::from_sqlite_home(
        AbsolutePathBuf::from_absolute_path(&dir).map_err(|_| "invalid state")?,
    );
    let db = StateRuntime::init(sqlite, "openai".into())
        .await
        .map_err(|_| "state unavailable")?;
    let (tx, mut rx) = mpsc::channel(64);
    let stop = CancellationToken::new();
    let config = RemoteControlStartConfig {
        server_name: Some(name.to_string()),
        runtime_auth: None,
        remote_control_url: mock_port
            .map(|p| format!("http://127.0.0.1:{p}/backend-api/"))
            .unwrap_or_else(|| BASE.into()),
        installation_id: id.clone(),
        policy: RemoteControlPolicy::Allowed,
    };
    let (task, control) = start_remote_control(
        config,
        Some(db),
        auth.clone(),
        tx,
        stop.clone(),
        None,
        RemoteControlStartupMode::EnabledEphemeral,
    )
    .await
    .map_err(|_| "transport unavailable")?;
    let writers: Writers = Arc::new(Mutex::new(HashMap::new()));
    let event_writers = writers.clone();
    let event_host = host.to_string();
    let event_auth = auth.clone();
    let event_account = account_key.clone();
    let event_stop = stop.clone();
    let events = tokio::spawn(async move {
        while let Some(event) = rx.recv().await {
            if self::account_key(&event_auth).as_deref() != Some(event_account.as_str()) {
                event_stop.cancel();
                break;
            }
            let value = match event {
                TransportEvent::ConnectionOpened {
                    connection_id,
                    writer,
                    ..
                } => {
                    let connection = connection_id.to_string();
                    event_writers
                        .lock()
                        .await
                        .insert(connection.clone(), writer);
                    json!({"op":"open","host":event_host,"connection":connection})
                }
                TransportEvent::ConnectionClosed { connection_id } => {
                    let connection = connection_id.to_string();
                    event_writers.lock().await.remove(&connection);
                    json!({"op":"close","host":event_host,"connection":connection})
                }
                TransportEvent::IncomingMessage {
                    connection_id,
                    message,
                } => {
                    json!({"op":"message","host":event_host,"connection":connection_id.to_string(),"message":message})
                }
                TransportEvent::DaemonShutdown => break,
            };
            if output.send(value).await.is_err() {
                break;
            }
        }
        event_writers.lock().await.clear();
    });
    Ok(Host {
        name: name.into(),
        dir: root.into(),
        account_key,
        installation_id: id,
        auth,
        seen_connected: false,
        control,
        stop,
        task,
        events,
        writers,
    })
}

async fn shutdown(host: Host, key: &str, out: &mpsc::Sender<Value>) {
    host.stop.cancel();
    host.events.abort();
    let _ = host.events.await;
    for connection in host.writers.lock().await.keys() {
        let _ = out
            .send(json!({"op":"close","host":key,"connection":connection}))
            .await;
    }
    let mut task = host.task;
    if timeout(Duration::from_secs(5), &mut task).await.is_err() {
        task.abort();
    }
}

async fn command(
    cmd: Value,
    hosts: &mut HashMap<String, Host>,
    out: mpsc::Sender<Value>,
) -> Result<Value> {
    let op = cmd["op"].as_str().ok_or("invalid operation")?;
    let key = cmd["host"].as_str().ok_or("invalid host")?;
    if op == "start" || op == "mockStart" {
        let name = cmd["name"].as_str().ok_or("invalid name")?;
        let dir = PathBuf::from(cmd["dir"].as_str().ok_or("invalid state")?);
        let mock_port = if op == "mockStart" {
            if env::var("AGW_ALLOW_MOCK").as_deref() != Ok("1") {
                return Err("mock disabled");
            }
            Some(
                cmd["port"]
                    .as_u64()
                    .and_then(|p| u16::try_from(p).ok())
                    .filter(|p| *p != 0)
                    .ok_or("invalid mock port")?,
            )
        } else {
            None
        };
        if let Some(existing) = hosts.get(key) {
            if existing.name != name || existing.dir != dir {
                return Err("host already started");
            }
        } else {
            let h = start(key, name, &dir, out.clone(), mock_port).await?;
            hosts.insert(key.into(), h);
        }
    }
    if op == "stop" {
        if let Some(h) = hosts.remove(key) {
            shutdown(h, key, &out).await;
        }
        return Ok(json!({"status":"stopped"}));
    }
    let h = hosts.get(key).ok_or("host not started")?;
    match op {
        "start" | "mockStart" | "status" => {
            let status = h.control.status();
            Ok(
                json!({"status":format!("{:?}",status.status).to_lowercase(),"name":h.name,
                "installationId":h.installation_id,"environmentId":status.environment_id,
                "accountKey":h.account_key}),
            )
        }
        "sync-version" => {
            if account_key(&h.auth).as_deref() != Some(h.account_key.as_str()) {
                return Err("account changed");
            }
            timeout(Duration::from_secs(30), h.control.sync_host_metadata())
                .await
                .map_err(|_| "host update timed out")?
                .map_err(|_| "host update unavailable")?;
            Ok(json!({"synced":true,"version":include_str!("../COMPAT_VERSION").trim()}))
        }
        "pair" => {
            let pair = timeout(
                Duration::from_secs(20),
                h.control
                    .start_pairing(RemoteControlPairingStartParams { manual_code: true }, None),
            )
            .await
            .map_err(|_| "pair unavailable")?
            .map_err(|_| "pair unavailable")?;
            serde_json::to_value(pair).map_err(|_| "pair unavailable")
        }
        "clients" => {
            let mut cursor = None;
            let mut count = 0usize;
            let mut clients = Vec::new();
            let detail = cmd["detail"].as_bool().unwrap_or(false);
            for _ in 0..100 {
                let id = h.control.status().environment_id.ok_or("not connected")?;
                let page = timeout(
                    Duration::from_secs(20),
                    h.control.list_clients(RemoteControlClientsListParams {
                        environment_id: id,
                        cursor,
                        limit: Some(100),
                        order: None,
                    }),
                )
                .await
                .map_err(|_| "clients unavailable")?
                .map_err(|_| "clients unavailable")?;
                count += page.data.len();
                if detail {
                    for client in &page.data {
                        clients.push(
                            json!({"clientId":client.client_id,"displayName":client.display_name,
                            "deviceType":client.device_type,"platform":client.platform,
                            "lastSeenAt":client.last_seen_at}),
                        );
                    }
                }
                cursor = page.next_cursor;
                if cursor.is_none() {
                    return Ok(if detail {
                        json!({"count":count,"clients":clients})
                    } else {
                        json!({"count":count})
                    });
                }
            }
            Err("clients unavailable")
        }
        "revoke" => {
            let client_id = cmd["clientId"]
                .as_str()
                .filter(|s| !s.is_empty() && s.len() <= 256 && !s.chars().any(char::is_control))
                .ok_or("invalid client")?;
            let environment_id = h.control.status().environment_id.ok_or("not connected")?;
            timeout(
                Duration::from_secs(20),
                h.control.revoke_client(RemoteControlClientsRevokeParams {
                    environment_id,
                    client_id: client_id.into(),
                }),
            )
            .await
            .map_err(|_| "revoke unavailable")?
            .map_err(|_| "revoke unavailable")?;
            Ok(json!({}))
        }
        "send" => {
            let connection = cmd["connection"].as_str().ok_or("invalid connection")?;
            let message = cmd
                .get("message")
                .filter(|v| v.is_object())
                .ok_or("invalid message")?
                .clone();
            let writer = h
                .writers
                .lock()
                .await
                .get(connection)
                .cloned()
                .ok_or("connection closed")?;
            writer
                .send(QueuedOutgoingMessage::new(OutgoingMessage::Raw(message)))
                .await
                .map_err(|_| "connection closed")?;
            Ok(json!({}))
        }
        _ => Err("invalid operation"),
    }
}

#[tokio::main]
async fn main() {
    std::panic::set_hook(Box::new(|_| {}));
    // stdout is a private protocol channel. Never log input, output, codes or errors from the upstream.
    let (out, mut rx) = mpsc::channel::<Value>(128);
    let writer = tokio::spawn(async move {
        let mut stdout = tokio::io::stdout();
        while let Some(value) = rx.recv().await {
            let Ok(mut bytes) = serde_json::to_vec(&value) else {
                break;
            };
            bytes.push(b'\n');
            if stdout.write_all(&bytes).await.is_err() || stdout.flush().await.is_err() {
                break;
            }
        }
    });
    let mut hosts: HashMap<String, Host> = HashMap::new();
    let mut lines = BufReader::new(tokio::io::stdin()).lines();
    let mut tick = tokio::time::interval(Duration::from_secs(1));
    loop {
        let line = tokio::select! {
            line = lines.next_line() => match line { Ok(Some(line)) => line, _ => break },
            _ = tick.tick() => {
                let mut stale = Vec::new();
                for (key, host) in hosts.iter_mut() {
                    let status = format!("{:?}", host.control.status().status);
                    if status == "Connected" { host.seen_connected = true; }
                    if account_key(&host.auth).as_deref() != Some(host.account_key.as_str())
                        || (host.seen_connected && status == "Disabled") {
                        stale.push(key.clone());
                    }
                }
                for key in stale {
                    if let Some(host) = hosts.remove(&key) { shutdown(host, &key, &out).await; }
                }
                continue;
            }
        };
        if line.len() > 8 * 1024 * 1024 {
            break;
        }
        let Ok(cmd) = serde_json::from_str::<Value>(&line) else {
            continue;
        };
        let Some(id) = cmd["id"].as_str().map(str::to_owned) else {
            continue;
        };
        let host = cmd["host"].as_str().unwrap_or("").to_owned();
        let response = match command(cmd, &mut hosts, out.clone()).await {
            Ok(result) => json!({"op":"reply","host":host,"id":id,"result":result}),
            Err(error) => json!({"op":"reply","host":host,"id":id,"error":error}),
        };
        if out.send(response).await.is_err() {
            break;
        }
    }
    for (key, host) in hosts {
        shutdown(host, &key, &out).await;
    }
    drop(out);
    let _ = timeout(Duration::from_secs(3), writer).await;
}
