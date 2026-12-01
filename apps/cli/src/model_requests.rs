use std::{collections::BTreeSet, io::{self, Write}, path::{Path, PathBuf}};

use arca_core::application::model_requests::{self, DetailedResponse, Failure, Prepared};
use clap::{Args, Subcommand};
use serde_json::{json, Value};

use crate::{
    command::{ensure_export_target_absent, parse_identity, write_new_private_export, Cli},
    input::{json_file, text_file},
    output::{query_output, CliError, CommandOutput},
    projection::safe_path,
};

#[derive(Debug, Subcommand)]
pub enum RequestCommand {
    /// List saved Profiles with a callable route and their configuration revisions.
    #[command(visible_alias = "targets")]
    List,
    /// Show the exact endpoint, authentication header name and redacted body.
    Preview {
        #[command(flatten)]
        request: RequestArgs,
    },
    /// Send a Request or a Chat turn to the selected Provider. May incur API costs.
    Send {
        #[command(flatten)]
        request: RequestArgs,
        /// Write a new private JSON file with Provider details and available reasoning.
        #[arg(long)]
        response_out: Option<PathBuf>,
        /// Save the completed text conversation to a new private JSON file.
        #[arg(long, conflicts_with = "raw")]
        history_out: Option<PathBuf>,
        /// Print any Provider-supplied reasoning after the answer in terminal output.
        #[arg(long)]
        reasoning: bool,
    },
    /// Run the same text request against two to six saved Profiles concurrently.
    Compare {
        #[arg(required = true, num_args = 2..=6, value_parser = parse_identity)]
        profiles: Vec<String>,
        /// Request JSON with prompt, optional history and generation options.
        #[arg(long)]
        file: PathBuf,
        #[arg(long)]
        stream: bool,
    },
}

#[derive(Debug, Args)]
pub struct RequestArgs {
    #[arg(value_parser = parse_identity)]
    profile_id: String,
    /// Request JSON. Use - for stdin.
    #[arg(long)]
    file: PathBuf,
    /// Require the exact Profile and Provider revision returned by request list.
    #[arg(long)]
    revision: Option<String>,
    /// Read custom non-authentication HTTP headers from a JSON object.
    #[arg(long)]
    headers: Option<PathBuf>,
    /// Overall request timeout in seconds (1–600, default 120).
    #[arg(long)]
    timeout: Option<u64>,
    /// Forward a JSON body verbatim on the saved route.
    #[arg(long)]
    raw: bool,
    /// Select streaming on the saved route.
    #[arg(long, conflicts_with = "agent")]
    stream: bool,
    /// Replay a private JSON array from a previous --history-out.
    #[arg(long, conflicts_with = "raw")]
    history: Option<PathBuf>,
    /// Use the calculator and local time for Chat Completions or Web Search for Responses.
    #[arg(long, conflicts_with = "raw")]
    agent: bool,
}

pub fn dispatch(cli: &Cli, command: &RequestCommand) -> Result<CommandOutput, CliError> {
    match command {
        RequestCommand::List => {
            cli.reject_mutation_options()?;
            query_output("model.request.list", json!({"targets": model_requests::targets().map_err(failure)?}))
        }
        RequestCommand::Preview { request } => {
            cli.reject_mutation_options()?;
            let (prepared, _) = prepare(request)?;
            preview(&prepared)
        }
        RequestCommand::Send { request, response_out, history_out, reasoning } => {
            confirm_send_flags(cli)?;
            let (mut prepared, input) = prepare(request)?;
            if cli.dry_run { return preview(&prepared); }
            check_exports(response_out.as_deref(), history_out.as_deref())?;
            send(cli, request, &mut prepared, input, response_out.as_deref(), history_out.as_deref(), *reasoning)
        }
        RequestCommand::Compare { profiles, file, stream } => {
            confirm_send_flags(cli)?;
            compare(cli, profiles, file, *stream)
        }
    }
}

fn confirm_send_flags(cli: &Cli) -> Result<(), CliError> {
    if cli.accept_risk || (cli.yes && cli.dry_run) {
        return Err(CliError::new("option_not_applicable", "use --dry-run to preview or send the explicit model request"));
    }
    Ok(())
}

fn prepare(args: &RequestArgs) -> Result<(Prepared, Option<Value>), CliError> {
    if [Some(args.file.as_path()), args.history.as_deref(), args.headers.as_deref()]
        .into_iter().filter(|path| *path == Some(Path::new("-"))).count() > 1
    {
        return Err(CliError::new("option_conflict", "request, headers, and history cannot share stdin"));
    }
    let revision = args.revision.as_deref();
    if args.raw {
        let mut prepared = model_requests::prepare_raw(&args.profile_id, revision, text_file(&args.file)?, args.stream)
            .map_err(failure)?;
        configure(&mut prepared, args)?;
        return Ok((prepared, None));
    }
    let mut input = json_file(&args.file)?;
    if let Some(history) = &args.history {
        let object = input.as_object_mut().ok_or_else(|| CliError::new("invalid_request", "request must be a JSON object"))?;
        if object.contains_key("history") {
            return Err(CliError::new("option_conflict", "use either --history or the request's history field"));
        }
        object.insert("history".into(), json_file(history)?);
    }
    let mut prepared = model_requests::prepare_text(&args.profile_id, revision, input.clone(), args.stream)
        .map_err(failure)?;
    configure(&mut prepared, args)?;
    Ok((prepared, Some(input)))
}

fn configure(prepared: &mut Prepared, args: &RequestArgs) -> Result<(), CliError> {
    if args.agent { prepared.enable_agent_tools().map_err(failure)?; }
    if let Some(seconds) = args.timeout { prepared.set_timeout(seconds).map_err(failure)?; }
    if let Some(path) = &args.headers {
        let headers = serde_json::from_value(json_file(path)?)
            .map_err(|_| CliError::new("invalid_headers", "provide a JSON map from header names to string values"))?;
        prepared.set_headers(headers).map_err(failure)?;
    }
    Ok(())
}

fn preview(prepared: &Prepared) -> Result<CommandOutput, CliError> {
    query_output("model.request.preview", model_requests::preview(prepared).map_err(failure)?)
}

fn check_exports(response: Option<&Path>, history: Option<&Path>) -> Result<(), CliError> {
    if response.is_some() && response == history {
        return Err(CliError::new("option_conflict", "choose distinct response and history output files"));
    }
    for path in [response, history].into_iter().flatten() {
        ensure_export_target_absent(path)?;
    }
    Ok(())
}

fn send(cli: &Cli, args: &RequestArgs, prepared: &mut Prepared, input: Option<Value>,
        response_out: Option<&Path>, history_out: Option<&Path>, reasoning: bool) -> Result<CommandOutput, CliError> {
    let include_response = response_out.is_some() || args.raw;
    let reply = if args.agent {
        prepared.execute_agent(include_response)
    } else {
        prepared.execute_detailed(include_response, |delta| {
            if !cli.json {
                let mut stdout = io::stdout().lock();
                stdout.write_all(delta.as_bytes()).and_then(|_| stdout.flush())
                    .map_err(|_| Failure::new(499, "output_failed", "Could not write the response to stdout."))?;
            }
            Ok(())
        })
    }.map_err(failure)?;
    if let (Some(path), Some(input)) = (history_out, input) {
        let mut history = input["history"].as_array().cloned().unwrap_or_default();
        history.push(json!({"role":"user", "content":input["prompt"]}));
        history.push(json!({"role":"assistant", "content":reply.response.text}));
        export(path, &json!(history))?;
    }
    if let Some(path) = response_out {
        export(path, &json!(reply))?;
    }
    let mut human = if reply.response.streamed && !cli.json {
        String::new()
    } else if reply.response.text.is_empty() {
        reply.provider_response.as_ref().map_or_else(String::new, |value| value.to_string())
    } else {
        reply.response.text.clone()
    };
    if reasoning {
        if let Some(reasoning) = &reply.response.reasoning {
            human.push_str(&format!("\n\nReasoning\n{reasoning}"));
        }
    }
    if reply.response.streamed && !cli.json && human.is_empty() {
        io::stdout().lock().write_all(b"\n").map_err(|_| CliError::new("output_failed", "could not finish terminal output"))?;
    }
    let mut data = response_data(&reply);
    if args.raw && response_out.is_none() {
        data["provider_response"] = json!(reply.provider_response);
    }
    if let Some(path) = response_out { data["response_file"] = json!(safe_path(&path.to_string_lossy())); }
    if let Some(path) = history_out { data["history_file"] = json!(safe_path(&path.to_string_lossy())); }
    Ok(CommandOutput::new("model.request.send", response_out.is_some() || history_out.is_some(), data, human))
}

fn response_data(reply: &DetailedResponse) -> Value {
    json!({"response": reply.response})
}

fn export(path: &Path, value: &Value) -> Result<(), CliError> {
    let mut text = serde_json::to_string_pretty(value)
        .map_err(|_| CliError::new("output_failed", "could not serialize the private export"))?;
    text.push('\n');
    write_new_private_export(path, &text).map_err(|error| error.with_detail("request_completed", true))
}

fn compare(cli: &Cli, profiles: &[String], file: &Path, stream: bool) -> Result<CommandOutput, CliError> {
    if profiles.iter().collect::<BTreeSet<_>>().len() != profiles.len() || !(2..=6).contains(&profiles.len()) {
        return Err(CliError::new("invalid_model_selection", "choose two to six distinct Profile IDs"));
    }
    let input = json_file(file)?;
    let prepared = profiles.iter().map(|id| model_requests::prepare_text(id, None, input.clone(), stream))
        .collect::<Result<Vec<_>, _>>().map_err(failure)?;
    if cli.dry_run {
        let previews = prepared.iter().map(model_requests::preview).collect::<Result<Vec<_>, _>>().map_err(failure)?;
        return query_output("model.request.compare.preview", json!({"requests": previews}));
    }
    let results = std::thread::scope(|scope| {
        let tasks = prepared.into_iter().map(|request| scope.spawn(move || {
            request.execute_detailed(false, |_| Ok(()))
        })).collect::<Vec<_>>();
        tasks.into_iter().map(|task| task.join().unwrap_or_else(|_| Err(Failure::new(500, "worker_failed", "The comparison worker failed."))))
            .collect::<Vec<_>>()
    });
    let mut human = Vec::with_capacity(results.len());
    let data = profiles.iter().zip(results).map(|(id, result)| match result {
        Ok(reply) => {
            human.push(format!("{id}\n{}", reply.response.text));
            json!({"profile_id":id, "ok":true, "response":reply.response})
        }
        Err(error) => {
            human.push(format!("{id}\n{}", error.message));
            json!({"profile_id":id, "ok":false, "error":error})
        }
    }).collect::<Vec<_>>();
    Ok(CommandOutput::new("model.request.compare", false, json!({"results":data}), human.join("\n\n")))
}

fn failure(error: Failure) -> CliError {
    let mut result = CliError::new(error.code, error.message);
    if let Some(status) = error.upstream_status { result = result.with_detail("upstream_status", status); }
    if let Some(parameter) = error.parameter { result = result.with_detail("parameter", parameter); }
    result
}
