"""Separate mobile scratch directories from explicitly selected read-only projects."""

from dataclasses import replace
from pathlib import Path
import re

from .config import mkdir, project_read_only
from . import diagnostics
from .workspace import (
    PROJECTLESS,
    READ_ONLY_PROJECTS,
    DirectoryPreparationError,
    Workspace,
    WorkspaceError,
    allowed,
    local_path,
)


class Locations:
    def __init__(self, profile, scratch):
        self.project = Workspace(profile.root, read_only=project_read_only(profile))
        # Project write grants must not remap existing projectless sessions.
        self.scratch = Workspace(mkdir(scratch)) if profile.kind in READ_ONLY_PROJECTS else None

    def locate(self, value, *, stored=False):
        root = self.project.root
        diagnostics.workspace("outside")
        path = local_path(root, value)
        if self.scratch and value and Path(value).is_absolute():
            relative = path.relative_to(root)
            external = not Path(value).is_relative_to(root)
            # The mobile client can derive its home from echo $HOME (project
            # root) or codexHome.parent. Both spellings identify one private
            # Documents/Codex tree. Persist only the external alias so older
            # threads with an actual project cwd keep their original identity.
            if relative.is_relative_to(PROJECTLESS) and (external or not stored):
                diagnostics.workspace("homeAlias" if external else "projectAlias")
                return self.scratch, self.scratch.root / relative
        diagnostics.workspace(
            "readonlyProject" if self.project.read_only else "project"
        )
        return self.project, path

    def visible(self, bound, path):
        if bound is self.project:
            return str(path)
        relative = path.relative_to(bound.root)
        if not relative.is_relative_to(PROJECTLESS):
            raise WorkspaceError("Protected workspace path")
        for base in (self.project.root.parent, Path.home()):
            if not (base / PROJECTLESS).is_relative_to(self.project.root):
                return str(base / relative)
        raise WorkspaceError("Invalid workspace path")

    def cwd(self, value, *, existing=True, stored=False):
        bound, path = self.locate(value, stored=stored)
        if existing:
            bound.check_root()
            path = allowed(bound.root, str(path))
        return self.visible(bound, path)

    def context(self, profile, meta, state, native):
        bound, path = self.locate(meta["cwd"], stored=True)
        bound.check_root()
        if bound is self.scratch:
            # Expose precisely this conversation's directory to the worker.
            # Keep its original backend kind, so the OS write denial still applies.
            if allowed(bound.root, str(path)) != path:
                raise WorkspaceError("Workspace moved")
            profile = replace(profile, root=path)
            meta = dict(meta, cwd=str(path))
        return profile.context(meta, state, native)

    def _translate(self, method, params):
        field = "cwd" if method == "command/exec" else "path"
        raw = params.get(field)
        try:
            bound, path = self.locate(raw)
            if bound is self.project:
                return bound, params
            translated = {**params, field: str(path)}
            if method == "fs/createUniqueDirectory":
                prefix = params.get("resolveSymlinksThrough")
                if prefix is not None:
                    if (
                        not isinstance(prefix, str)
                        or not Path(prefix).is_absolute()
                        or ".." in Path(prefix).parts
                        or not Path(raw).parent.is_relative_to(prefix)
                    ):
                        raise WorkspaceError("Invalid workspace ancestor")
                    translated.pop("resolveSymlinksThrough")
                if raw.rstrip("/").endswith("/."):
                    raise WorkspaceError("Invalid workspace path")
            return bound, translated
        except (ValueError, OSError) as exc:
            if method == "fs/createUniqueDirectory":
                raise DirectoryPreparationError("Could not prepare workspace") from exc
            raise

    def request(self, method, params):
        if method == "fs/createDirectory":
            diagnostics.workspace(
                None, "exclusive" if params.get("recursive") is False else "recursive"
            )
        elif method == "fs/createUniqueDirectory":
            diagnostics.workspace(None, "unique")
        raw = params.get("path")
        if method == "fs/getMetadata" and isinstance(raw, str) and Path(raw).name == ".git":
            if not Path(raw).is_absolute():
                raise WorkspaceError("Expected an absolute workspace path")
            bound, directory = self.locate(str(Path(raw).parent))
            return bound.metadata({"path": str(directory / ".git")})
        bound, translated = self._translate(method, params)
        if (
            bound is self.scratch
            and method == "fs/createDirectory"
            and translated.get("recursive") is False
        ):
            # The client may already have seen the parent on another device.
            # Materialize only the conventional scaffolding in scratch. Never
            # pre-create the requested leaf or turn a collision into success.
            path = Path(translated["path"])
            parts = path.relative_to(bound.root / PROJECTLESS).parts
            if len(parts) <= 1 or (
                len(parts) == 2 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", parts[0])
            ):
                bound.create({"path": str(path.parent), "recursive": True})
        result = bound.request(method, translated)
        if bound is self.project:
            return result
        if method == "fs/createUniqueDirectory":
            result["path"] = self.visible(bound, Path(result["path"]))
        if method == "command/exec":
            result["stdout"] = result["stdout"].replace(
                str(bound.root), str(self.project.root.parent)
            )
        return result
