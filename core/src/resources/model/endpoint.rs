//! Validation and assembly of Provider URLs and protocol paths.

use crate::domain::types::ModelProtocol;

pub fn normalize_provider_base_url(base_url: &str) -> Result<String, String> {
    let base_url = base_url.trim().trim_end_matches('/');
    let lower = base_url.to_ascii_lowercase();
    if base_url.contains(['<', '>', '{', '}'])
        || ["%3c", "%3e", "%7b", "%7d"].iter().any(|marker| lower.contains(marker))
    {
        return Err("Provider Base URL contains a placeholder; enter your account or region endpoint".into());
    }
    if base_url.is_empty() || base_url.chars().any(char::is_whitespace) {
        return Err("Provider Base URL is required and cannot contain whitespace".into());
    }
    let parsed = url::Url::parse(base_url)
        .map_err(|error| format!("Provider Base URL must be a valid http(s) URL: {error}"))?;
    if !matches!(parsed.scheme(), "http" | "https")
        || parsed.host_str().is_none()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.query().is_some()
        || parsed.fragment().is_some()
    {
        return Err(
            "Provider Base URL must be an http(s) URL without credentials, query, or fragment"
                .into(),
        );
    }
    Ok(base_url.to_string())
}

pub fn normalize_model_catalog_url(model_catalog_url: &str) -> Result<String, String> {
    let model_catalog_url = model_catalog_url.trim();
    if model_catalog_url.is_empty() || model_catalog_url.chars().any(char::is_whitespace) {
        return Err("Models list URL cannot contain whitespace".into());
    }
    let parsed = url::Url::parse(model_catalog_url)
        .map_err(|error| format!("Models list URL must be a valid http(s) URL: {error}"))?;
    if !matches!(parsed.scheme(), "http" | "https")
        || parsed.host_str().is_none()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.fragment().is_some()
    {
        return Err(
            "Models list URL must be an http(s) URL without credentials or a fragment".into(),
        );
    }
    Ok(model_catalog_url.to_string())
}

pub fn normalize_provider_portal_url(portal_url: &str) -> Result<String, String> {
    let portal_url = portal_url.trim();
    if portal_url.is_empty() || portal_url.chars().any(char::is_whitespace) {
        return Err("Provider portal URL cannot contain whitespace".into());
    }
    let parsed = url::Url::parse(portal_url)
        .map_err(|error| format!("Provider portal URL must be a valid HTTPS URL: {error}"))?;
    if parsed.scheme() != "https"
        || parsed.host_str().is_none()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.fragment().is_some()
    {
        return Err("Provider portal URL must be an HTTPS URL without credentials or a fragment".into());
    }
    if parsed.query_pairs().any(|(name, _)| {
        matches!(name.to_ascii_lowercase().as_str(),
            "key" | "api_key" | "apikey" | "token" | "access_token" | "secret"
            | "password" | "authorization" | "credential" | "sig" | "signature")
    }) {
        return Err("Provider portal URL must not contain credential query parameters".into());
    }
    Ok(portal_url.to_string())
}

pub fn normalize_endpoint_path(endpoint_path: &str) -> Result<String, String> {
    let endpoint_path = endpoint_path.trim();
    if endpoint_path.is_empty() {
        return Err("Endpoint Path is required".into());
    }
    if endpoint_path.chars().any(char::is_whitespace)
        || endpoint_path.contains('#')
        || endpoint_path.contains('?')
        || endpoint_path.contains("://")
        || endpoint_path.starts_with("//")
        || endpoint_path.contains('\\')
    {
        return Err(
            "Endpoint Path must be a relative path without a host, query, fragment, whitespace, or backslash"
                .into(),
        );
    }
    let normalized = format!("/{}", endpoint_path.trim_start_matches('/'));
    for segment in normalized.split('/') {
        let segment = segment.to_ascii_lowercase();
        let decoded_dots = segment.replace("%2e", ".");
        if matches!(decoded_dots.as_str(), "." | "..")
            || segment.contains("%2f")
            || segment.contains("%5c")
        {
            return Err("Endpoint Path cannot contain path traversal segments".into());
        }
    }
    let first = normalized
        .trim_start_matches('/')
        .split('/')
        .next()
        .unwrap_or_default();
    if !endpoint_path.starts_with('/') && (first.contains('.') || first.contains(':')) {
        return Err("Endpoint Path cannot contain a domain or URI scheme".into());
    }
    Ok(normalized)
}

pub fn full_request_url(base_url: &str, endpoint_path: &str) -> Result<String, String> {
    Ok(format!(
        "{}{}",
        normalize_provider_base_url(base_url)?,
        normalize_endpoint_path(endpoint_path)?
    ))
}

pub(super) fn protocol_client_base_url(
    base_url: &str,
    protocol: &ModelProtocol,
    endpoint_path: &str,
) -> Result<String, String> {
    let endpoint_path = normalize_endpoint_path(endpoint_path)?;
    let request_url = full_request_url(base_url, &endpoint_path)?;
    let suffix = protocol.default_endpoint_path();
    let Some(client_base) = request_url.strip_suffix(suffix) else {
        return Err(format!(
            "Endpoint Path '{endpoint_path}' must end with the protocol path '{suffix}'"
        ));
    };
    normalize_provider_base_url(client_base)
}
