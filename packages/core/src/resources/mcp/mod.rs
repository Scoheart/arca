//! MCP asset, catalog, observation, codec, and writer implementation.

pub mod adapter;
pub mod applier;
pub mod codec;
pub mod differ;
pub mod disabled;
pub mod deepseek_harness_adapter;
pub mod effective;
pub mod json_adapter;
pub mod ops;
pub mod r#override;
pub mod registry;
pub mod scanner;
mod shared_catalog;
pub mod sources;
pub mod toml_adapter;
pub mod toml_list_adapter;
pub mod yaml_adapter;
pub(crate) mod inspection;

pub(crate) mod builtin;
