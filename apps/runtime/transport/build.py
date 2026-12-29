#!/usr/bin/env python3
"""Prepare pinned official sources, patch only the build copy, then build locally."""

from pathlib import Path
import json, os, re, shutil, subprocess, tarfile, tempfile, urllib.request

HERE = Path(__file__).resolve().parent
TARGET = HERE / "target"
VENDOR = TARGET / "vendor"
SHA = "861f720cba7a0ca8d9e5460bdae363d0f229753e"
REPOS = {
    "openai-oss-forks/crossterm": "dba8a0c326f197ff20ad2653cbecd736eb8374d0",
    "hyperium/h3": "e07e69412876f7e26f026bd75a48b2704d8c8283",
    "microsoft/mxc": "d666552e8d88074f337ac522973341221f5f15cb",
    "helix-editor/nucleo": "4253de9faabb4e5c6d81d946a5e35a90f87347ee",
    "modelcontextprotocol/rust-sdk": "3a03a8418e431cea9329c0956e4f680c99e6047b",
    "dzbarsky/rules_rust": "b56cbaa8465e74127f1ea216f813cd377295ad81",
    "openai-oss-forks/tokio-tungstenite": "7a920470d62138955446b64220c7609e46ad770e",
    "openai-oss-forks/tungstenite-rs": "e19950ef7828cb311e6d51a6bedcebf0192e055c",
}
PATCHES = {
    "openai-oss-forks/crossterm": {"crossterm": "."},
    "hyperium/h3": {"h3": "h3", "h3-quinn": "h3-quinn"},
    "microsoft/mxc": {"mxc-sdk": "src/mxc-sdk"},
    "helix-editor/nucleo.git": {"nucleo": ".", "nucleo-matcher": "matcher"},
    "modelcontextprotocol/rust-sdk": {
        "rmcp": "crates/rmcp",
        "rmcp-macros": "crates/rmcp-macros",
    },
    "dzbarsky/rules_rust": {"runfiles": "rust/runfiles"},
    "openai-oss-forks/tokio-tungstenite": {"tokio-tungstenite": "."},
    "openai-oss-forks/tungstenite-rs": {"tungstenite": "."},
}


def repo_dir(repo):
    return repo.replace(".git", "").replace("/", "-")


def download(repo, sha, dest):
    if dest.is_dir():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        archive = Path(tmp) / "source.tar.gz"
        request = urllib.request.Request(
            f"https://codeload.github.com/{repo}/tar.gz/{sha}",
            headers={"User-Agent": "agent-gateway-build"},
        )
        with (
            urllib.request.urlopen(request, timeout=180) as src,
            archive.open("wb") as out,
        ):
            shutil.copyfileobj(src, out)
        extracted = Path(tmp) / "extract"
        extracted.mkdir()
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(extracted, filter="data")
        children = list(extracted.iterdir())
        if len(children) != 1 or not children[0].is_dir():
            raise RuntimeError("unexpected source archive")
        children[0].rename(dest)


def replace_once(path, old, new):
    s = path.read_text()
    if s.count(old) != 1:
        raise RuntimeError(f"patch context mismatch: {path.name}")
    path.write_text(s.replace(old, new, 1))


def prepare():
    VENDOR.mkdir(parents=True, exist_ok=True)
    codex = VENDOR / "codex"
    git = VENDOR / "git-sources"
    # Optional trusted local seed; normal installs fetch by the pinned revision.
    snapshot = (
        Path(os.environ["AGW_VENDOR_SNAPSHOT"])
        if os.environ.get("AGW_VENDOR_SNAPSHOT")
        else None
    )
    if (
        snapshot
        and ("source_sha=" + SHA)
        not in (snapshot / "local-status.log").read_text().splitlines()
    ):
        raise RuntimeError("The selected local seed is not the pinned version")
    if not codex.exists():
        if snapshot and (snapshot / "current/codex-rs/app-server-transport").is_dir():
            shutil.copytree(snapshot / "current", codex, symlinks=True)
        else:
            download("openai/codex", SHA, codex)
    git.mkdir(exist_ok=True)
    for repo, sha in REPOS.items():
        dest = git / repo_dir(repo)
        if dest.exists():
            continue
        local = snapshot / "git-sources" / repo_dir(repo) if snapshot else None
        if local and local.is_dir():
            shutil.copytree(local, dest, symlinks=True)
        else:
            download(repo, sha, dest)
    transport = codex / "codex-rs/app-server-transport/src"
    marker = VENDOR / ".patch-version"
    if not marker.exists():
        replace_once(
            transport / "transport/remote_control/mod.rs",
            "pub struct RemoteControlStartConfig {",
            "pub struct RemoteControlStartConfig {\n    pub server_name: Option<String>,",
        )
        controller = transport / "transport/remote_control/controller.rs"
        replace_once(
            controller,
            "let server_name = gethostname().to_string_lossy().trim().to_string();",
            "let server_name = self.config.server_name.clone().unwrap_or_else(|| gethostname().to_string_lossy().trim().to_string());",
        )
        replace_once(
            controller,
            "server_name: gethostname().to_string_lossy().trim().to_string(),",
            "server_name: config.server_name.clone().unwrap_or_else(|| gethostname().to_string_lossy().trim().to_string()),",
        )
        replace_once(
            transport / "outgoing_message.rs",
            "pub enum OutgoingMessage {",
            "pub enum OutgoingMessage {\n    /// An unmodified JSON-RPC frame from an external dispatcher.\n    Raw(serde_json::Value),",
        )
        marker.write_text("1\n")
    # A source checkout uses Cargo's placeholder 0.0.0. The gateway advertises
    # a tested protocol baseline with its own build metadata, also at initialize.
    remote = transport / "transport/remote_control"
    version = (HERE / "COMPAT_VERSION").read_text().strip()
    if not re.fullmatch(r"0\.[1-9]\d*\.\d+\+agw\." + SHA[:7], version):
        raise RuntimeError("Check the release baseline for the pinned Codex revision")
    if marker.read_text().strip() == "1":
        replace_once(
            remote / "server_api.rs",
            'app_server_version: env!("CARGO_PKG_VERSION"),',
            'app_server_version: include_str!("agw_version.txt"),',
        )
        replace_once(
            remote / "controller.rs",
            "impl RemoteControlHandle {",
            'include!("agw_sync_metadata.rs");\n\nimpl RemoteControlHandle {',
        )
        marker.write_text("2\n")
    login = codex / "codex-rs/login/src/auth"
    if marker.read_text().strip() == "2":
        replace_once(
            login / "default_client.rs",
            'let build_version = env!("CARGO_PKG_VERSION");',
            'let build_version = include_str!("agw_version.txt");',
        )
        marker.write_text("3\n")
    if marker.read_text().strip() != "3":
        raise RuntimeError("Unexpected transport patch version")
    for target, content in (
        (remote / "agw_version.txt", version),
        (login / "agw_version.txt", version),
        (remote / "agw_sync_metadata.rs", (HERE / "sync_metadata.rs").read_text()),
    ):
        if not target.exists() or target.read_text() != content:
            target.write_text(content)
    q = json.dumps
    config = []
    for repo, packages in PATCHES.items():
        config.append(f"[patch.{q('https://github.com/' + repo)}]")
        for name, relative in packages.items():
            config.append(
                f"{name} = {{ path = {q(str(git / repo_dir(repo) / relative))} }}"
            )
    config.append("[patch.crates-io]")
    for name, repo in [
        ("crossterm", "openai-oss-forks/crossterm"),
        ("tokio-tungstenite", "openai-oss-forks/tokio-tungstenite"),
        ("tungstenite", "openai-oss-forks/tungstenite-rs"),
    ]:
        config.append(f"{name} = {{ path = {q(str(git / repo_dir(repo)))} }}")
    config.append('[patch."ssh://git@github.com/openai-oss-forks/tungstenite-rs.git"]')
    config.append(
        f"tungstenite = {{ path = {q(str(git / 'openai-oss-forks-tungstenite-rs'))} }}"
    )
    (TARGET / "build-config.toml").write_text("\n".join(config) + "\n")


def main():
    prepare()
    cargo_home = TARGET / "cargo-home"
    cargo_home.mkdir(exist_ok=True)
    # Copy the existing registry cache, never write to the user's Cargo home.
    registry = Path.home() / ".cargo/registry"
    if registry.is_dir() and not (cargo_home / "registry").exists():
        if os.uname().sysname == "Darwin":
            subprocess.run(
                ["cp", "-cR", str(registry), str(cargo_home / "registry")], check=True
            )
        else:
            shutil.copytree(registry, cargo_home / "registry", symlinks=True)
    env = os.environ.copy()
    env.update(
        RUSTFLAGS=f"{env.get('RUSTFLAGS', '')} --remap-path-prefix={Path.home()}=/build --remap-path-prefix={HERE}=/src",
        CARGO_HOME=str(cargo_home),
        CARGO_TARGET_DIR=str(TARGET),
        CARGO_PROFILE_DEV_DEBUG="0",
        CARGO_INCREMENTAL="0",
        CARGO_BUILD_JOBS=env.get("CARGO_BUILD_JOBS", "4"),
    )
    subprocess.run(
        ["cargo", "--config", str(TARGET / "build-config.toml"), "build", "--locked"],
        cwd=HERE,
        env=env,
        check=True,
    )


if __name__ == "__main__":
    main()
