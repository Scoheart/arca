//! The Request & Chat workbench's local calculator and clock, plus Provider web search.
use std::collections::BTreeSet;

use serde_json::{json, Value};

use super::{DetailedResponse, Failure, Prepared, stream::Format, wire};
use crate::domain::types::ModelProtocol;

impl Prepared {
    pub fn enable_agent_tools(&mut self) -> Result<(), Failure> {
        if self.raw_body.is_some() {
            return Err(Failure::bad("Built-in Agent tools require a text request."));
        }
        match self.target.protocol {
            ModelProtocol::OpenaiCompletions => {
                self.body["tools"] = device_tools();
            }
            ModelProtocol::OpenaiResponses => {
                let include = self.body.as_object_mut().expect("encoded text request is an object")
                    .entry("include").or_insert_with(|| json!([]));
                let fields = include.as_array_mut().filter(|rows| rows.iter().all(Value::is_string))
                    .ok_or_else(|| Failure::bad("Include must be a list of response fields."))?;
                let sources = "web_search_call.action.sources";
                if !fields.iter().any(|field| field == sources) {
                    fields.push(json!(sources));
                }
                self.body["tools"] = json!([{ "type": "web_search" }]);
                self.body["tool_choice"] = json!("required");
            }
            _ => return Err(Failure::bad("Built-in Agent tools require Chat Completions or OpenAI Responses.")),
        }
        self.format = Format::Json;
        self.body["stream"] = json!(false);
        if let Some(object) = self.body.as_object_mut() {
            object.remove("stream_options");
        }
        Ok(())
    }

    pub fn execute_agent(&mut self, include_response: bool) -> Result<DetailedResponse, Failure> {
        if self.format != Format::Json || self.body["tools"].as_array().is_none() || self.raw_body.is_some() {
            return Err(Failure::bad("Prepare the built-in Agent tools before running them."));
        }
        if self.target.protocol == ModelProtocol::OpenaiResponses {
            return self.execute_detailed(include_response, |_| Ok(()));
        }
        for _ in 0..5 {
            let mut reply = self.execute_inner(true, true, true, |_| Ok(()))?;
            let message = &reply.provider_response.as_ref().expect("requested response capture")["choices"][0]["message"];
            let Some(calls) = message["tool_calls"].as_array().filter(|calls| !calls.is_empty()) else {
                if reply.response.text.trim().is_empty() {
                    wire::checked_text(String::new(), reply.response.finish)?;
                }
                if !include_response { reply.provider_response = None; }
                return Ok(reply);
            };
            let results = run_calls(calls)?;
            let messages = self.body["messages"].as_array_mut().expect("tool mode uses text messages");
            messages.push(json!({"role":"assistant", "content":message["content"], "tool_calls":calls}));
            messages.extend(results);
        }
        Err(Failure::new(502, "agent_tool_limit", "The model exceeded the five-request limit for built-in tools."))
    }
}

fn device_tools() -> Value {
    json!([
        {"type":"function", "function":{
            "name":"calculator", "description":"Calculate a sum, difference, product or quotient.",
            "parameters":{"type":"object", "properties":{
                "operation":{"type":"string", "enum":["add", "subtract", "multiply", "divide"]},
                "left":{"type":"number"}, "right":{"type":"number"},
            }, "required":["operation", "left", "right"], "additionalProperties":false},
        }},
        {"type":"function", "function":{
            "name":"current_time", "description":"Read the current date and time in the device time zone.",
            "parameters":{"type":"object", "properties":{}, "additionalProperties":false},
        }},
    ])
}

fn run_calls(calls: &[Value]) -> Result<Vec<Value>, Failure> {
    let invalid = || Failure::new(502, "invalid_tool_call", "The Provider requested an unsupported or invalid tool call.");
    if calls.len() > 8 {
        return Err(invalid());
    }
    let mut ids = BTreeSet::new();
    calls.iter().map(|call| {
        let id = call["id"].as_str().filter(|id| !id.is_empty() && id.len() <= 128
            && !id.chars().any(char::is_control) && ids.insert(*id)).ok_or_else(invalid)?;
        if call["type"] != "function" { return Err(invalid()); }
        let function = &call["function"];
        let raw = function["arguments"].as_str().filter(|raw| raw.len() <= 4096).ok_or_else(invalid)?;
        let args: Value = serde_json::from_str(raw).map_err(|_| invalid())?;
        let result = match function["name"].as_str() {
            Some("current_time") if args.as_object().is_some_and(|fields| fields.is_empty()) => {
                chrono::Local::now().to_rfc3339()
            }
            Some("calculator") => calculate(&args).ok_or_else(invalid)?.to_string(),
            _ => return Err(invalid()),
        };
        Ok(json!({"role":"tool", "tool_call_id":id, "content":result}))
    }).collect()
}

fn calculate(args: &Value) -> Option<f64> {
    if args.as_object()?.len() != 3 { return None; }
    let left = args["left"].as_f64()?;
    let right = args["right"].as_f64()?;
    let result = match args["operation"].as_str()? {
        "add" => left + right,
        "subtract" => left - right,
        "multiply" => left * right,
        "divide" if right != 0.0 => left / right,
        _ => return None,
    };
    result.is_finite().then_some(result)
}
