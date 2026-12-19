//! Restricted local control interface for the Agent Gateway.
use super::gate;
use serde_json::{json, Value};

const UNAVAILABLE: &str = "Agent Gateway 暂时不可用。";
const INVALID: &str = "Agent Gateway 响应无效。";

fn valid_host(host: &str) -> bool {
    let bytes = host.as_bytes();
    !bytes.is_empty()
        && bytes.len() <= 40
        && bytes[0].is_ascii_lowercase()
        && bytes.iter().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'_' || *b == b'-')
}

/// Execute one allowlisted request. Pairing material is never included in errors.
pub fn request(op: &str, host: Option<&str>) -> Result<Value, String> {
    if !matches!(op, "status" | "enable" | "disable" | "pairView" | "clients") {
        return Err("不支持的 Agent Gateway 操作。".into());
    }
    if host.is_some_and(|h| !valid_host(h)) || (op != "status" && host.is_none()) {
        return Err("无效的 Agent Gateway 主机。".into());
    }
    let operation = || {
        let result = exchange(&json!({ "op": op, "host": host }))?;
        if op == "pairView" {
            let object = result.as_object().ok_or(INVALID)?;
            if object.len() != 2 || !object.contains_key("qr") || !object.contains_key("expiresAt") {
                return Err(INVALID.into());
            }
            let rows = object["qr"].as_array().ok_or(INVALID)?;
            if rows.is_empty() || rows.len() > 177
                || rows.iter().any(|row| row.as_array().is_none_or(|cells|
                    cells.len() != rows.len() || cells.iter().any(|cell| !cell.is_boolean())))
                || object["expiresAt"].as_u64().is_none()
            {
                return Err(INVALID.into());
            }
        }
        Ok(result)
    };
    if matches!(op, "enable" | "disable" | "pairView") {
        gate::write(operation)
    } else {
        gate::query(operation)
    }
}

#[cfg(unix)]
fn exchange(request: &Value) -> Result<Value, String> {
    use std::fs;
    use std::io::{Read, Write};
    use std::os::unix::fs::{FileTypeExt, MetadataExt};
    use std::os::unix::net::UnixStream;
    use std::time::{Duration, Instant};

    const MAX_RESPONSE: usize = 1024 * 1024;
    let dir = dirs::home_dir().ok_or(UNAVAILABLE)?.join(".agent-gateway");
    let socket = dir.join("control.sock");
    let uid = rustix::process::geteuid().as_raw();
    let directory = fs::symlink_metadata(&dir).map_err(|_| UNAVAILABLE)?;
    if !directory.is_dir() || directory.uid() != uid || directory.mode() & 0o777 != 0o700 {
        return Err(UNAVAILABLE.into());
    }
    let before = fs::symlink_metadata(&socket).map_err(|_| UNAVAILABLE)?;
    if !before.file_type().is_socket() || before.uid() != uid || before.mode() & 0o777 != 0o600 {
        return Err(UNAVAILABLE.into());
    }
    // A full local listen backlog must not hold the frontend worker indefinitely.
    // At most one connector may remain blocked in the kernel at any time.
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::mpsc;
    static CONNECTING: AtomicBool = AtomicBool::new(false);
    if CONNECTING.swap(true, Ordering::AcqRel) { return Err(UNAVAILABLE.into()); }
    let (sender, receiver) = mpsc::sync_channel(1);
    let connect_path = socket.clone();
    let started = std::thread::Builder::new().name("arca-gateway-connect".into()).spawn(move || {
        let result = UnixStream::connect(connect_path);
        CONNECTING.store(false, Ordering::Release);
        let _ = sender.send(result);
    });
    if started.is_err() {
        CONNECTING.store(false, Ordering::Release);
        return Err(UNAVAILABLE.into());
    }
    let mut stream = receiver.recv_timeout(Duration::from_secs(5)).map_err(|_| UNAVAILABLE)?
        .map_err(|_| UNAVAILABLE)?;
    let after = fs::symlink_metadata(&socket).map_err(|_| UNAVAILABLE)?;
    let dir_after = fs::symlink_metadata(&dir).map_err(|_| UNAVAILABLE)?;
    if before.dev() != after.dev() || before.ino() != after.ino()
        || directory.dev() != dir_after.dev() || directory.ino() != dir_after.ino()
        || !after.file_type().is_socket() || after.uid() != uid || after.mode() & 0o777 != 0o600
        || !dir_after.is_dir() || dir_after.uid() != uid || dir_after.mode() & 0o777 != 0o700
    {
        return Err(UNAVAILABLE.into());
    }
    let timeout = Duration::from_secs(5);
    stream.set_write_timeout(Some(timeout)).map_err(|_| UNAVAILABLE)?;
    let mut data = serde_json::to_vec(request).map_err(|_| INVALID)?;
    data.push(b'\n');
    stream.write_all(&data).map_err(|_| UNAVAILABLE)?;
    let deadline = Instant::now() + timeout;
    let mut response = Vec::new();
    let mut chunk = [0u8; 8192];
    loop {
        let remaining = deadline.checked_duration_since(Instant::now()).ok_or(UNAVAILABLE)?;
        if remaining.is_zero() { return Err(UNAVAILABLE.into()); }
        stream.set_read_timeout(Some(remaining)).map_err(|_| UNAVAILABLE)?;
        let count = stream.read(&mut chunk).map_err(|_| UNAVAILABLE)?;
        if count == 0 { return Err(INVALID.into()); }
        let end = chunk[..count].iter().position(|byte| *byte == b'\n');
        let length = end.unwrap_or(count);
        if response.len() + length > MAX_RESPONSE { return Err(INVALID.into()); }
        response.extend_from_slice(&chunk[..length]);
        if end.is_some() { break; }
    }
    let envelope: Value = serde_json::from_slice(&response).map_err(|_| INVALID)?;
    if envelope.get("error").is_some() { return Err(UNAVAILABLE.into()); }
    envelope.get("result").cloned().ok_or_else(|| INVALID.into())
}

#[cfg(not(unix))]
fn exchange(_: &Value) -> Result<Value, String> {
    Err(UNAVAILABLE.into())
}
