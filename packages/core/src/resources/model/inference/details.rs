//! Collect only Provider-supplied reasoning and safe diagnostics.
use std::collections::{BTreeMap, BTreeSet};

use serde::Serialize;
use serde_json::Value;
use zeroize::Zeroizing;

use crate::{domain::types::ModelProtocol, logging};

const MAX_REASONING: usize = 2 * 1024 * 1024;
const MAX_EVENTS: usize = 4096;
const MAX_EXPORTED_EVENT_BYTES: usize = 4 * 1024 * 1024;

#[derive(Serialize)]
pub(super) struct StreamEvent {
    event: String,
    data: Value,
}

pub(super) struct Capture {
    reasoning: Option<Zeroizing<String>>,
    events: Option<Vec<StreamEvent>>,
    event_bytes: usize,
    events_truncated: bool,
}

impl Capture {
    pub(super) fn new(reasoning: bool, events: bool) -> Self {
        Self {
            reasoning: reasoning.then(|| Zeroizing::new(String::new())),
            events: events.then(Vec::new),
            event_bytes: 0,
            events_truncated: false,
        }
    }

    pub(super) fn stream(&mut self, protocol: &ModelProtocol, event: &str, value: &Value, credential: Option<&str>) {
        if let Some(events) = self.events.as_mut().filter(|_| !self.events_truncated) {
            let bytes = value.to_string().len();
            if events.len() >= MAX_EVENTS || self.event_bytes + bytes > MAX_EXPORTED_EVENT_BYTES {
                self.events_truncated = true;
            } else {
                let name = if event.is_empty() { "data" } else { event };
                self.event_bytes += bytes;
                events.push(StreamEvent { event: redact_text(name, credential, 96), data: value.clone() });
            }
        }
        if self.reasoning.is_none() {
            return;
        }

        use ModelProtocol::*;
        match protocol {
            OpenaiCompletions => self.append(chat_reasoning(&value["choices"][0]["delta"])),
            OpenaiResponses => match event {
                "response.reasoning_summary_text.delta" | "response.reasoning_text.delta" => {
                    self.append(value["delta"].as_str());
                }
                "response.completed" | "response.incomplete" if self.reasoning.as_ref().is_some_and(|text| text.is_empty()) => {
                    self.document(protocol, &value["response"]);
                }
                _ => {}
            },
            AnthropicMessages => {
                self.append(value["delta"]["thinking"].as_str().or_else(|| value["content_block"]["thinking"].as_str()));
            }
            GeminiGenerateContent => self.document(protocol, value),
            GeminiInteractions if value["delta"]["type"] == "thought_summary" => {
                self.summary(&value["delta"]["content"]);
            }
            AwsBedrockConverse => self.append(value.pointer("/delta/reasoningContent/text").and_then(Value::as_str)),
            _ => {}
        }
    }

    pub(super) fn document(&mut self, protocol: &ModelProtocol, value: &Value) {
        if self.reasoning.is_none() {
            return;
        }
        use ModelProtocol::*;
        match protocol {
            OpenaiCompletions => self.append(chat_reasoning(&value["choices"][0]["message"])),
            OpenaiResponses => {
                for output in entries(&value["output"]).filter(|item| item["type"] == "reasoning") {
                    self.summary(&output["summary"]);
                }
            }
            AnthropicMessages => {
                for block in entries(&value["content"]).filter(|item| item["type"] == "thinking") {
                    self.append(block["thinking"].as_str());
                }
            }
            GeminiGenerateContent => {
                for part in entries(&value["candidates"][0]["content"]["parts"]).filter(|part| part["thought"] == true) {
                    self.append(part["text"].as_str());
                }
            }
            GeminiInteractions => {
                for output in entries(&value["steps"]).chain(entries(&value["outputs"])) {
                    if matches!(output["type"].as_str(), Some("thought" | "thought_summary")) {
                        self.summary(output.get("summary").or_else(|| output.get("content")).unwrap_or(output));
                    }
                }
            }
            AwsBedrockConverse => {
                for block in entries(&value["output"]["message"]["content"]) {
                    self.append(block.pointer("/reasoningContent/reasoningText/text").and_then(Value::as_str));
                }
            }
        }
    }

    fn summary(&mut self, value: &Value) {
        self.append(value["text"].as_str().or_else(|| value.as_str()));
        for item in entries(value) {
            self.append(item["text"].as_str());
        }
    }

    fn append(&mut self, fragment: Option<&str>) {
        if let (Some(text), Some(fragment)) = (&mut self.reasoning, fragment) {
            if text.len() + fragment.len() <= MAX_REASONING {
                text.push_str(fragment);
            } else {
                // Do not emit a partial credential when the aggregate limit is hit.
                self.reasoning = None;
            }
        }
    }

    pub(super) fn finish(self, credential: Option<&str>) -> (Option<String>, Vec<StreamEvent>, bool) {
        let reasoning = self.reasoning.filter(|text| !text.trim().is_empty())
            .map(|text| redact_text(&text, credential, MAX_REASONING));
        let mut events = self.events.unwrap_or_default();
        if let Some(token) = credential {
            redact_split_credentials(&mut events, token);
        }
        for event in &mut events {
            redact(&mut event.data, credential);
        }
        (reasoning, events, self.events_truncated)
    }
}

// Repeated JSON fields carry successive fragments of a single text value
// (including function arguments). Remove that field's fragments if they echo
// the configured credential, even when the credential spans several frames.
fn redact_split_credentials(events: &mut [StreamEvent], credential: &str) {
    let mut fields = BTreeMap::<Vec<PathPart>, Zeroizing<String>>::new();
    let mut path = Vec::new();
    for event in events.iter_mut() {
        visit_strings(&mut event.data, &mut path, &mut |path, text| {
            fields.entry(path.to_vec()).or_default().push_str(text);
        });
    }
    let sensitive: BTreeSet<_> = fields.into_iter()
        .filter_map(|(path, text)| text.contains(credential).then_some(path)).collect();
    if sensitive.is_empty() { return; }
    for event in events {
        visit_strings(&mut event.data, &mut path, &mut |path, text| {
            if sensitive.contains(path) { *text = "[REDACTED]".into(); }
        });
    }
}

#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
enum PathPart {
    Key(String),
    Index(usize),
}

fn visit_strings(value: &mut Value, path: &mut Vec<PathPart>, visit: &mut impl FnMut(&[PathPart], &mut String)) {
    match value {
        Value::String(text) => visit(path, text),
        Value::Array(items) => {
            for (index, item) in items.iter_mut().enumerate() {
                path.push(PathPart::Index(index));
                visit_strings(item, path, visit);
                path.pop();
            }
        }
        Value::Object(map) => {
            for (key, item) in map {
                path.push(PathPart::Key(key.clone()));
                visit_strings(item, path, visit);
                path.pop();
            }
        }
        _ => {}
    }
}

fn entries(value: &Value) -> impl Iterator<Item = &Value> {
    value.as_array().into_iter().flatten()
}

fn chat_reasoning(message: &Value) -> Option<&str> {
    message["reasoning_content"].as_str().or_else(|| message["reasoning"].as_str())
}

fn redact_text(text: &str, credential: Option<&str>, limit: usize) -> String {
    let replaced;
    let text = if let Some(token) = credential.filter(|token| text.contains(token)) {
        replaced = text.replace(token, "[REDACTED]");
        &replaced
    } else {
        text
    };
    logging::redact_text(text, limit)
}

pub(crate) fn redact(value: &mut Value, credential: Option<&str>) {
    match value {
        Value::String(text) => *text = redact_text(text, credential, MAX_REASONING),
        Value::Array(items) => items.iter_mut().for_each(|item| redact(item, credential)),
        Value::Object(map) => {
            for (key, mut item) in std::mem::take(map) {
                if logging::is_sensitive_field_key(&key) {
                    item = Value::String("[REDACTED]".into());
                } else {
                    redact(&mut item, credential);
                }
                map.insert(redact_text(&key, credential, MAX_REASONING), item);
            }
        }
        _ => {}
    }
}
