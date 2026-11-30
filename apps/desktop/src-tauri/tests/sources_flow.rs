// End-to-end for the source-based catalog: add a local config file as a source,
// confirm its servers populate the catalog, toggle it off/on, and remove it.
// HOME/ARCA_HOME are redirected to a temp dir so ~/.arca stays isolated. No network.
use std::fs;
use tauri::async_runtime::block_on;

use desktop_lib::commands::{
    add_builtin_collection, add_local_source, get_registry_snapshot, list_registry, remove_source,
    set_source_enabled,
};

#[test]
fn local_source_flow_populates_toggles_and_removes() {
    let th = arca_core::testenv::TestHome::new("sources");
    let home = th.home.clone();

    // A standard mcpServers config file the user "adds" as a local source.
    let cfg = home.join("team-mcp.json");
    fs::write(
        &cfg,
        r#"{"account":{"token":"must-not-be-cached"},"history":{"enabled":true},"mcpServers":{
            "team-git-fixture":{"command":"npx","args":["-y","git-mcp"]},
            "team-wiki-fixture":{"url":"https://deepwiki.example/mcp","type":"http"}
        }}"#,
    )
    .unwrap();

    let builtin_count = arca_core::registry::builtin_registry().len();
    let first = block_on(get_registry_snapshot()).unwrap();
    assert_eq!(first.entries.len(), builtin_count);
    assert!(first.sources.is_empty(), "built-ins require no source registration");

    // Add it as a local source.
    let view = block_on(add_local_source(cfg.display().to_string(), Some("团队配置".into())))
        .expect("add_local_source should succeed");
    assert_eq!(view.kind, "local");
    assert_eq!(view.server_count, 2);
    let id = view.id.clone();

    // Its two servers now populate the catalog, tagged with the source origin.
    let cat = block_on(list_registry()).unwrap();
    assert_eq!(cat.len(), builtin_count + 2, "both servers should join the bundled catalog");
    assert_eq!(cat.iter().filter(|e| e
        .origin
        .as_ref()
        .map(|o| o.kind == "local" && o.source.as_deref() == Some(id.as_str()))
        .unwrap_or(false)).count(), 2);
    assert!(cat
        .iter()
        .any(|e| e.name == "team-git-fixture" && e.transport() == "stdio"));
    assert!(cat
        .iter()
        .any(|e| e.name == "team-wiki-fixture" && e.transport() == "http"));

    // The cached copy exists under ~/.arca/assets/mcps/sources/local/.
    let cached = arca_core::paths::local_sources_dir()
        .join(format!("{id}.json"));
    assert!(
        cached.exists(),
        "cached local copy should exist at {cached:?}"
    );
    let cached_text = fs::read_to_string(&cached).unwrap();
    assert!(cached_text.contains("mcpServers"));
    assert!(!cached_text.contains("account"));
    assert!(!cached_text.contains("history"));
    assert!(!cached_text.contains("must-not-be-cached"));

    // Disabling the source removes its servers from the catalog…
    block_on(set_source_enabled(id.clone(), false)).unwrap();
    assert_eq!(
        block_on(list_registry()).unwrap().len(),
        builtin_count,
        "disabled source contributes nothing"
    );
    // …and re-enabling brings them back.
    block_on(set_source_enabled(id.clone(), true)).unwrap();
    assert_eq!(block_on(list_registry()).unwrap().len(), builtin_count + 2);

    // Removing the source leaves the bundled catalog.
    block_on(remove_source(id.clone())).unwrap();
    assert_eq!(block_on(list_registry()).unwrap().len(), builtin_count);
    assert!(!cached.exists(), "cached file should be deleted on remove");

    // An explicit bundled snapshot remains supported without duplicate cards.
    let curated = block_on(add_builtin_collection()).expect("add_builtin_collection should succeed");
    assert_eq!(curated.kind, "local");
    assert_eq!(curated.name, "Arca 精选");
    assert_eq!(curated.server_count as usize, builtin_count);
    assert_eq!(block_on(get_registry_snapshot()).unwrap().catalog.len(), builtin_count);
}
