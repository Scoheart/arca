//! Terminal and browser model requests use the same saved routes and credentials.
use serde_json::Value;

use crate::resources::model::inference;

pub use inference::{DetailedResponse, Failure, Prepared, Target};

pub fn targets() -> Result<Vec<Target>, Failure> {
    super::gate::read(inference::targets)
}

pub fn prepare_text(
    profile_id: &str, revision: Option<&str>, input: Value, streaming: bool,
) -> Result<Prepared, Failure> {
    super::gate::read(|| inference::prepare_text_input(profile_id, revision, input, streaming))
}

pub fn prepare_raw(
    profile_id: &str, revision: Option<&str>, body: String, streaming: bool,
) -> Result<Prepared, Failure> {
    super::gate::read(|| inference::prepare_raw_input(profile_id, revision, body, streaming))
}

pub fn preview(request: &Prepared) -> Result<Value, Failure> {
    inference::redacted_preview(request)
}
