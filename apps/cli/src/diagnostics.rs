//! Diagnostic adapters. Core owns discovery, capture lifecycle, record parsing
//! and redaction.
use std::path::{self, Path, PathBuf};
use std::thread;
use std::time::{Duration, Instant};

use arca_core::application::{capture, logs as core_logs, traces};
use clap::Subcommand;
use serde_json::{json, Value};

use crate::command::{ensure_export_target_absent, Cli};
use crate::output::{query_output, CliError, CommandOutput, Palette};
use crate::projection::{safe_path, safe_url};
use crate::review::{execute_direct_mutation, MutationOptions};

#[derive(Debug, Subcommand)]
pub enum LogsCommand {
    /// Show local diagnostic log file paths and sizes.
    Path,
    /// Inspect recent redacted local diagnostic log records.
    Show {
        /// Only show WARN, ERROR, and PANIC records.
        #[arg(long)]
        errors: bool,
        /// Filter records by stage prefix or substring.
        #[arg(long)]
        stage: Option<String>,
        /// Filter records by exact operation_id.
        #[arg(long)]
        operation: Option<String>,
        #[arg(long, default_value_t = 50, value_parser = clap::value_parser!(u16).range(1..=500))]
        limit: u16,
    },
}

#[derive(Debug, Subcommand)]
pub enum TraceCommand {
    /// List locally discovered conversation sessions without reading full bodies.
    List {
        #[arg(long)]
        agent: Option<String>,
        #[arg(long, default_value_t = 50, value_parser = clap::value_parser!(u16).range(1..=500))]
        limit: u16,
    },
    /// Read a page or an exact revision-bound event. Imported files are local only.
    Show {
        session: Option<String>,
        #[arg(long, conflicts_with = "session", required_unless_present = "session")]
        file: Option<PathBuf>,
        #[arg(long, conflicts_with = "event")]
        cursor: Option<String>,
        #[arg(long, requires = "revision")]
        event: Option<String>,
        #[arg(long, requires = "event")]
        revision: Option<String>,
    },
    /// Identify a local JSON or JSONL trace for use with show or export --file.
    Import { file: PathBuf },
    /// Export a redacted revision-bound event and its paired tool results.
    Export {
        session: Option<String>,
        #[arg(long, conflicts_with = "session", required_unless_present = "session")]
        file: Option<PathBuf>,
        #[arg(long)]
        event: String,
        #[arg(long)]
        revision: String,
        #[arg(long, visible_alias = "output")]
        out: PathBuf,
    },
}

#[derive(Debug, Subcommand)]
pub enum CaptureCommand {
    /// Download and verify Arca's private capture runtime (no system install).
    #[command(visible_alias = "install-engine")]
    Prepare,
    /// Discover supported capture launchers and exact running process targets.
    Environment,
    /// Show the effective capture egress and where it was resolved.
    Proxy { agent: String },
    /// Prepare the public capture CA certificate for manual trust on macOS.
    Certificate,
    /// Launch a fresh Agent with the capture CA, without recording traffic.
    Launch {
        #[arg(long)]
        agent: String,
        #[arg(long)]
        directory: Option<String>,
    },
    /// Read a verified live state, including a session owned by another Arca.
    #[command(visible_alias = "snapshot")]
    State { session: String },
    /// Read live flow changes. A revision from a different process triggers a reset.
    Delta {
        session: String,
        #[arg(long)]
        revision: Option<String>,
        /// Wait this many seconds for the first change, returning the initial delta and update.
        #[arg(long, value_name = "SECONDS", value_parser = clap::value_parser!(u16).range(1..=3600))]
        watch: Option<u16>,
    },
    /// Record traffic in the foreground, stopping after a bounded duration.
    Run {
        #[arg(long)]
        agent: String,
        #[arg(long, required_unless_present = "launch", conflicts_with = "launch")]
        target: Option<String>,
        /// Launch a fresh Agent with the capture CA and record that instance.
        #[arg(long)]
        launch: bool,
        #[arg(long, requires = "launch")]
        directory: Option<String>,
        #[arg(long, default_value = "auto", value_parser = ["auto", "direct", "arca", "custom"])]
        egress: String,
        #[arg(long)]
        proxy: Option<String>,
        #[arg(long, default_value_t = 60, value_parser = clap::value_parser!(u16).range(1..=3600))]
        seconds: u16,
    },
    /// Stop recording a capture, including a session started by another Arca process.
    Stop { session: String },
    /// List saved capture sessions. Does not start or intercept any traffic.
    List {
        #[arg(long)]
        agent: Option<String>,
        #[arg(long, default_value_t = 50, value_parser = clap::value_parser!(u16).range(1..=500))]
        limit: u16,
    },
    /// List saved request summaries, or inspect one redacted request/response.
    Show {
        session: String,
        #[arg(long)]
        flow: Option<String>,
        #[arg(long, default_value_t = 100, value_parser = clap::value_parser!(u16).range(1..=5000))]
        limit: u16,
    },
    /// Export a redacted capture session or one request/response as JSON.
    Export {
        session: String,
        #[arg(long)]
        flow: Option<String>,
        #[arg(long, visible_alias = "output")]
        out: PathBuf,
    },
}

fn trace_session(session: &traces::TraceSession) -> Value {
    json!({"id": session.id, "source_id": session.source_id, "agent_name": session.agent_name,
        "format": session.format, "title": session.title,
        "project": session.project.as_deref().map(safe_path), "path": safe_path(&session.path),
        "modified_at": session.modified_at, "bytes": session.bytes, "imported": session.imported})
}

pub fn trace(cli: &Cli, command: &TraceCommand) -> Result<CommandOutput, CliError> {
    if !matches!(command, TraceCommand::Export { .. }) {
        cli.reject_mutation_options()?;
    }
    match command {
        TraceCommand::List { agent, limit } => {
            let index = traces::index().map_err(CliError::from_legacy)?;
            let sessions = index.sessions.iter().filter(|session| agent.as_ref().is_none_or(|agent|
                index.sources.iter().any(|source| source.id == session.source_id && source.agent_ids.contains(agent))
            )).collect::<Vec<_>>();
            query_output("trace.list", json!({"total": sessions.len(),
                "sessions": sessions.iter().take(usize::from(*limit)).map(|session| trace_session(session)).collect::<Vec<_>>(),
                "sources": index.sources, "warnings": index.warnings}))
        }
        TraceCommand::Show { session, file, cursor, event, revision } => {
            let id = trace_id(session.as_deref(), file.as_deref())?;
            if let Some(event) = event {
                let revision = revision.as_deref().ok_or_else(|| CliError::new("revision_required", "event detail requires the page revision"))?;
                let detail = traces::detail(&id, event, revision).map_err(CliError::from_legacy)?;
                query_output("trace.show", serde_json::to_value(detail)
                    .map_err(|error| CliError::private("serialization", error.to_string()))?)
            } else {
                let page = traces::page(&id, cursor.as_deref()).map_err(CliError::from_legacy)?;
                query_output("trace.show", json!({"session": trace_session(&page.session),
                    "events": page.events, "next_cursor": page.next_cursor,
                    "revision": page.revision, "warnings": page.warnings}))
            }
        }
        TraceCommand::Import { file } => {
            let session = traces::import(&absolute_path(file)?).map_err(CliError::from_legacy)?;
            query_output("trace.import", json!({"session": trace_session(&session)}))
        }
        TraceCommand::Export { session, file, event, revision, out } => {
            let options = diagnostic_options(cli, false)?;
            let id = trace_id(session.as_deref(), file.as_deref())?;
            let source = file.as_ref().map_or_else(|| format!("session {id}"), |path| format!("file {path:?}"));
            export_diagnostic(
                "trace.export", options, out,
                json!({"session_id": id, "event_id": event, "revision": revision}),
                &format!("redacted trace event {event:?} from {source}"),
                |destination| traces::export_detail(&id, event, revision, destination),
            )
        }
    }
}

fn trace_id(session: Option<&str>, file: Option<&Path>) -> Result<String, CliError> {
    // Re-establish the trusted locator in this process. An imported file
    // reference only survives through --file, never as a persisted path.
    if let Some(file) = file {
        return traces::import(&absolute_path(file)?)
            .map(|session| session.id)
            .map_err(CliError::from_legacy);
    }
    let id = session.ok_or_else(|| CliError::new("session_required", "choose a session or --file"))?;
    let index = traces::index().map_err(CliError::from_legacy)?;
    index.sessions.into_iter().find(|session| session.id == id).map(|session| session.id)
        .ok_or_else(|| CliError::new("session_not_found", "session is no longer in the local trace index"))
}

pub fn captured(cli: &Cli, command: &CaptureCommand) -> Result<CommandOutput, CliError> {
    if matches!(command, CaptureCommand::Environment | CaptureCommand::Proxy { .. }
        | CaptureCommand::State { .. } | CaptureCommand::Delta { .. } | CaptureCommand::List { .. }
        | CaptureCommand::Show { .. })
    {
        cli.reject_mutation_options()?;
    }
    match command {
        CaptureCommand::Prepare => review_diagnostic(
            "capture.prepare", diagnostic_options(cli, true)?,
            json!({"private_runtime": true, "verify_before_install": true}),
            "Download and verify the private Arca capture engine if needed.",
            || {
                let engine = capture::install_engine().map_err(CliError::from_legacy)?;
                // Readiness is the legacy result. Core can reuse its installed engine.
                Ok((false, json!({"engine": safe_path(&engine.to_string_lossy()), "ready": true})))
            },
        ),
        CaptureCommand::Environment => {
            let mut environment = capture::environment();
            environment.engine = environment.engine.as_deref().map(safe_path);
            query_output("capture.environment", json!(environment))
        }
        CaptureCommand::Proxy { agent } => {
            let mut route = capture::capture_proxy(agent).map_err(CliError::from_legacy)?;
            route.proxy_url = route.proxy_url.as_deref().map(safe_url);
            query_output("capture.proxy", json!(route))
        }
        CaptureCommand::Certificate => review_diagnostic(
            "capture.certificate", diagnostic_options(cli, false)?,
            json!({"prepare_public_certificate": true, "modify_system_trust": false}),
            "Prepare the public capture CA certificate for review in Keychain Access. This may install the private capture engine.",
            || {
                let path = capture::prepare_certificate().map_err(CliError::from_legacy)?;
                Ok((true, json!({"path": safe_path(&path.to_string_lossy())})))
            },
        ),
        CaptureCommand::Launch { agent, directory } => {
            let working_directory = directory.as_ref().map_or_else(
                || "using its default working directory".into(),
                |path| format!("with working directory {path:?}"),
            );
            review_diagnostic(
                "capture.launch", diagnostic_options(cli, false)?,
                json!({"agent_id": agent, "directory": directory.as_deref().map(safe_path)}),
                &format!("Launch a fresh {agent:?} instance with the capture CA, {working_directory}."),
                || {
                    let target = capture::launch_agent(agent, directory.as_deref()).map_err(CliError::from_legacy)?;
                    Ok((true, json!(target)))
                },
            )
        }
        CaptureCommand::State { session } => {
            let snapshot = capture::snapshot(session).map_err(CliError::from_legacy)?;
            query_output("capture.state", capture_snapshot(snapshot))
        }
        CaptureCommand::Delta { session, revision, watch } => {
            capture_delta(session, revision.as_deref(), *watch)
        }
        CaptureCommand::Run { agent, target, launch, directory, egress, proxy, seconds } => {
            let options = diagnostic_options(cli, true)?;
            let request = capture::StartCapture {
                agent_id: agent.clone(), target_id: target.clone().unwrap_or_default(),
                egress: egress.clone(), proxy_url: proxy.clone(),
            };
            let safe_target = target.as_deref().map(|id| {
                id.strip_prefix("app:").map_or_else(|| id.to_owned(), |path| format!("app:{}", safe_path(path)))
            });
            let proxy_url = proxy.as_deref().filter(|_| egress == "custom")
                .and_then(|url| arca_core::network::canonical_proxy_url(url).ok());
            let selection = target.as_ref().map_or_else(
                || format!("a fresh {agent:?} instance"),
                |target| format!("{agent:?} target {target:?}"),
            );
            review_diagnostic(
                "capture.run", options,
                json!({"agent_id": agent, "target_id": safe_target, "launch": launch,
                    "directory": directory.as_deref().map(safe_path), "egress": egress,
                    "proxy_url": proxy_url, "seconds": seconds}),
                &format!("Record traffic for {selection} using {egress} egress for up to {seconds} seconds. This may install the private capture engine."),
                || {
                    let snapshot = run_capture(request, *launch, directory.as_deref(), *seconds, cli.json)?;
                    Ok((true, capture_snapshot(snapshot)))
                },
            )
        }
        CaptureCommand::Stop { session } => review_diagnostic(
            "capture.stop", diagnostic_options(cli, false)?, json!({"session_id": session}),
            &format!("Stop recording capture session {session:?}."),
            || {
                let snapshot = capture::snapshot(session).map_err(CliError::from_legacy)?;
                let active = capture_active(&snapshot.status.state);
                let snapshot = if active { capture::stop(session).map_err(CliError::from_legacy)? } else { snapshot };
                Ok((active, capture_snapshot(snapshot)))
            },
        ),
        CaptureCommand::List { agent, limit } => {
            let sessions = capture::sessions().map_err(CliError::from_legacy)?;
            let sessions = sessions.iter().filter(|session| agent.as_ref().is_none_or(|agent| &session.agent_id == agent)).collect::<Vec<_>>();
            query_output("capture.list", json!({"total": sessions.len(), "sessions": sessions.iter()
                .take(usize::from(*limit)).map(|session| json!({"id": session.id,
                    "agent_id": session.agent_id, "agent_name": session.agent_name,
                    "target_name": session.target_name, "started_at": session.started_at,
                    "proxy_url": session.proxy_url.as_deref().map(safe_url)})).collect::<Vec<_>>()}))
        }
        CaptureCommand::Show { session, flow, limit } => {
            if let Some(flow) = flow {
                let mut record = capture::detail(session, flow).map_err(CliError::from_legacy)?;
                record.proxy_url = record.proxy_url.as_deref().map(safe_url);
                query_output("capture.show", json!(record))
            } else {
                // This listing is deliberately limited to saved records.
                let summaries = capture::summaries(session).map_err(CliError::from_legacy)?;
                query_output("capture.show", json!({"session_id": session, "source": "saved_records",
                    "total": summaries.len(), "flows": summaries.into_iter().take(usize::from(*limit)).collect::<Vec<_>>()}))
            }
        }
        CaptureCommand::Export { session, flow, out } => {
            let description = flow.as_ref().map_or_else(
                || format!("redacted capture session {session:?}"),
                |flow| format!("redacted request and response {flow:?} from session {session:?}"),
            );
            export_diagnostic(
                "capture.export", diagnostic_options(cli, false)?, out,
                json!({"session_id": session, "flow_id": flow}), &description,
                |destination| capture::export(session, flow.as_deref(), destination),
            )
        }
    }
}

fn capture_active(state: &str) -> bool {
    matches!(state, "starting" | "running")
}

fn run_capture(
    request: capture::StartCapture,
    launch: bool,
    directory: Option<&str>,
    seconds: u16,
    json_mode: bool,
) -> Result<capture::CaptureSnapshot, CliError> {
    let started = if launch {
        capture::start_fresh(request, directory)
    } else {
        capture::start(request)
    };
    let capture::CaptureSnapshot { session, status, .. } = started.map_err(CliError::from_legacy)?;
    let mut active = capture_active(&status.state);
    if !json_mode && active {
        eprintln!("Recording capture {} for up to {seconds} seconds.", session.id);
    }
    let until = Instant::now() + Duration::from_secs(u64::from(seconds));
    let mut revision = None;
    while active && wait_for_poll(until) {
        let current = capture::delta(&session.id, revision.as_deref()).map_err(|error| {
            let _ = capture::stop(&session.id);
            CliError::from_legacy(error)
        })?;
        active = capture_active(&current.status.state);
        revision = Some(current.revision);
    }
    capture::stop(&session.id).map_err(CliError::from_legacy)
}

fn capture_snapshot(mut snapshot: capture::CaptureSnapshot) -> Value {
    snapshot.session.proxy_url = snapshot.session.proxy_url.as_deref().map(safe_url);
    json!(snapshot)
}

fn capture_delta(session: &str, revision: Option<&str>, watch: Option<u16>) -> Result<CommandOutput, CliError> {
    let initial = capture::delta(session, revision).map_err(CliError::from_legacy)?;
    let Some(watch) = watch else { return query_output("capture.delta", capture_delta_data(initial)); };
    let until = Instant::now() + Duration::from_secs(u64::from(watch));
    let mut update = None;
    while capture_active(&initial.status.state) && wait_for_poll(until) {
        let next = capture::delta(session, Some(&initial.revision)).map_err(CliError::from_legacy)?;
        if next.revision != initial.revision || next.reset || next.status.state != initial.status.state
            || next.status.pids != initial.status.pids || next.status.message != initial.status.message
            || next.status.listen_address != initial.status.listen_address
        {
            update = Some(capture_delta_data(next));
            break;
        }
    }
    query_output("capture.delta", json!({"initial": capture_delta_data(initial), "update": update}))
}

fn capture_delta_data(mut delta: capture::CaptureDelta) -> Value {
    delta.session.proxy_url = delta.session.proxy_url.as_deref().map(safe_url);
    json!(delta)
}

fn wait_for_poll(until: Instant) -> bool {
    let remaining = until.saturating_duration_since(Instant::now());
    if remaining.is_zero() { return false; }
    thread::sleep(remaining.min(Duration::from_millis(250)));
    true
}

fn absolute_path(path: &Path) -> Result<PathBuf, CliError> {
    // Make relative CLI paths absolute without resolving symlinks that Core
    // must be able to reject at the point of use.
    path::absolute(path).map_err(|_| CliError::new("invalid_path", "cannot resolve the selected path"))
}

fn diagnostic_options(cli: &Cli, explicit_consent: bool) -> Result<MutationOptions, CliError> {
    if cli.accept_risk {
        return Err(CliError::new("option_not_applicable", "--accept-risk is only valid for reviewed Skill plans"));
    }
    let mut options = cli.mutation_options();
    // Existing prepare/run invocations already express the required intent.
    options.yes |= explicit_consent && !options.dry_run;
    options.validate()?;
    Ok(options)
}

fn review_diagnostic(
    command: &'static str,
    options: MutationOptions,
    plan: Value,
    review: &str,
    apply: impl FnOnce() -> Result<(bool, Value), CliError>,
) -> Result<CommandOutput, CliError> {
    let mut result = None;
    let review_output = execute_direct_mutation(command, options, plan, review, false, || {
        result = Some(apply()?);
        Ok(())
    })?;
    let Some((changed, data)) = result else { return Ok(review_output); };
    let mut output = query_output(command, data)?;
    output.changed = changed;
    Ok(output)
}

fn export_diagnostic(
    command: &'static str,
    options: MutationOptions,
    path: &Path,
    scope: Value,
    description: &str,
    write: impl FnOnce(&Path) -> Result<(), String>,
) -> Result<CommandOutput, CliError> {
    let path = absolute_path(path)?;
    ensure_export_target_absent(&path)?;
    let safe_destination = safe_path(&path.to_string_lossy());
    let review = format!("Export {description} to {path:?} as a new private file.");
    let result = execute_direct_mutation(
        command, options,
        json!({"path": safe_destination, "scope": scope, "create_new": true, "permissions": "0600"}),
        &review, false,
        || write(&path).map_err(CliError::from_legacy),
    )?;
    if !result.changed { return Ok(result); }
    Ok(CommandOutput::new(
        command, true,
        json!({"path": safe_destination, "permissions": "0600", "redacted": true}),
        format!("Exported {description} to {path:?}."),
    ))
}

pub fn logs(cli: &Cli, command: Option<&LogsCommand>) -> Result<CommandOutput, CliError> {
    cli.reject_mutation_options()?;
    let palette = Palette::new(cli.no_color || cli.json);
    match command {
        Some(LogsCommand::Path) => {
            let status = core_logs::status();
            let human = format!(
                "{}\n  logs dir:       {}\n  main log:       {} ({} B)\n  error log:      {} ({} B)\n  structured log: {} ({} B)",
                palette.bold("Arca local logs"),
                safe_path(&status.logs_dir),
                safe_path(&status.main_log_path),
                status.main_log_bytes,
                safe_path(&status.error_log_path),
                status.error_log_bytes,
                safe_path(&status.structured_log_path),
                status.structured_log_bytes,
            );
            Ok(CommandOutput::new(
                "logs.path",
                false,
                json!({
                    "session_id": status.session_id,
                    "logs_dir": safe_path(&status.logs_dir),
                    "main_log_path": safe_path(&status.main_log_path),
                    "error_log_path": safe_path(&status.error_log_path),
                    "structured_log_path": safe_path(&status.structured_log_path),
                    "main_log_bytes": status.main_log_bytes,
                    "error_log_bytes": status.error_log_bytes,
                    "structured_log_bytes": status.structured_log_bytes,
                }),
                human,
            ))
        }
        Some(LogsCommand::Show {
            errors,
            stage,
            operation,
            limit,
        }) => render_logs_show(
            palette,
            *errors,
            stage.clone(),
            operation.clone(),
            usize::from(*limit),
        ),
        None => render_logs_show(palette, false, None, None, 50),
    }
}

fn render_logs_show(
    palette: Palette,
    errors_only: bool,
    stage: Option<String>,
    operation_id: Option<String>,
    limit: usize,
) -> Result<CommandOutput, CliError> {
    let response = core_logs::list(core_logs::LogQuery {
        errors_only,
        stage,
        operation_id,
        request_id: None,
        limit: Some(limit),
    });
    let mut lines = vec![format!(
        "{} (error log: {})",
        palette.bold(&format!("Arca logs ({})", response.records.len())),
        safe_path(&response.status.error_log_path)
    )];
    if response.records.is_empty() {
        lines.push(format!("  {}", palette.dim("No matching log records.")));
    } else {
        for record in &response.records {
            let level_label = match record.level {
                core_logs::LogLevel::Info => palette.dim("INFO "),
                core_logs::LogLevel::Warn => palette.yellow("WARN "),
                core_logs::LogLevel::Error => palette.red("ERROR"),
                core_logs::LogLevel::Panic => palette.red("PANIC"),
            };
            let code_suffix = record
                .code
                .as_deref()
                .map(|code| format!(" [{code}]"))
                .unwrap_or_default();
            lines.push(format!(
                "  {} {} {}{} — {}",
                record.timestamp, level_label, record.stage, code_suffix, record.message
            ));
        }
    }
    Ok(CommandOutput::new(
        "logs.show",
        false,
        json!({
            "status": {
                "session_id": response.status.session_id,
                "logs_dir": safe_path(&response.status.logs_dir),
                "main_log_path": safe_path(&response.status.main_log_path),
                "error_log_path": safe_path(&response.status.error_log_path),
                "structured_log_path": safe_path(&response.status.structured_log_path),
                "main_log_bytes": response.status.main_log_bytes,
                "error_log_bytes": response.status.error_log_bytes,
                "structured_log_bytes": response.status.structured_log_bytes,
            },
            "total_matched": response.total_matched,
            "records": response.records,
        }),
        lines.join("\n"),
    ))
}
