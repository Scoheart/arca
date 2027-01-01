"""Host-scoped Codex protocol dispatch and lifecycle for native CLI threads."""

import asyncio
import base64
import contextlib
import json
import time
import uuid
from dataclasses import replace

from . import execution_environment, mobile_approval
from . import (
    assets,
    compat,
    diagnostics,
    dispatch,
    host_ops,
    library,
    session_ops,
    temporary,
    usage,
    workspace,
)
from . import protocol as rpc
from .backend import Backend, ModelCooldown
from .catalog import ADAPTERS, create
from .config import DEFAULT_MAX_ACTIVE_GLOBAL, HOME, mkdir
from .discovery import ModelDiscovery
from . import history_page
from .locations import Locations
from .models import preference_fields, selection_effort
from .store import Store, page, uid
from .submissions import client_id, queue_request, start_turn


class Echo(Backend):
    """No model, filesystem access or command execution. Used for physical pairing."""

    async def run(self, prompt, emit, approve):
        await emit(
            {"type": "text", "delta": self.ctx.options["label"] + " · " + prompt}
        )


class Host:
    def __init__(
        self, cfg, profile, account, status, factory=create, *, active_count=None
    ):
        self.profile = profile
        self.configured_profile = profile
        self.workspace = Locations(profile, HOME / "mobile" / account / profile.key)
        self.cfg = cfg
        self.status = status
        self.factory = factory
        self.store = Store(mkdir(HOME / "sessions" / account / profile.key))
        session_ops.repair_forks(self.store)
        self.account = account
        self.listeners = {}
        self.active = {}
        self.parent = None
        self.temporary = temporary.Temporary()
        # A standalone stdio host has no other hosts sharing its capacity.
        self.active_count = active_count or self.active.__len__
        self.global_limit = getattr(cfg, "global_limit", DEFAULT_MAX_ACTIVE_GLOBAL)
        self.failed = set()
        self.engines = {}
        self.model_cooldown = ModelCooldown()
        self.touched = {}
        self.approvals = {}
        self.closed = False
        self.on_turn_finished = None
        self.on_timing = None
        self.on_request_id = None
        self.preferences = HOME / "model-preferences" / (profile.key + ".json")
        self.use_catalog(profile)
        self.discovery = ModelDiscovery(profile, self.use_catalog)

    def use_catalog(self, profile):
        self.configured_profile = self.profile = profile
        self.default_effort = profile.choice().default_effort
        self.preference_version = None
        if self.preferences.is_file() and not self.preferences.is_symlink():
            with contextlib.suppress(OSError, ValueError):
                saved = json.loads(self.preferences.read_text())
                if not isinstance(saved, dict):
                    return
                if (
                    profile.mobile_approval is not None
                    and saved.get("mobile_approval") in mobile_approval.MODES
                ):
                    self.configured_profile = replace(
                        profile, mobile_approval=saved["mobile_approval"]
                    )
                selected = self.selected_profile(saved.get("model"))
                item = selected.choice()
                # An older release saved "medium" even for fixed models.
                self.profile = selected
                self.default_effort = item.default_effort
                self.preference_version = saved.get("version")
                self.default_effort = item.effort(saved.get("effort"))

    def selected_profile(self, value):
        configured = self.configured_profile
        model = configured.model(value)
        return (
            configured
            if model == configured.default
            else replace(configured, preferred=model)
        )

    def write_model_preferences(self, method, params):
        if params.get("filePath") not in (None, str(self.preferences)):
            raise ValueError("Invalid preferences path")
        if params.get("expectedVersion") not in (None, self.preference_version):
            raise ValueError("Stale preferences")
        fields = preference_fields(self.profile, method, params)
        # Validate the final pair, regardless of the editor's field order.
        selected = (
            self.selected_profile(fields["model"])
            if "model" in fields
            else self.profile
        )
        if "mobile_approval" in fields:
            selected = replace(selected, mobile_approval=fields["mobile_approval"])
        same = selected.default == self.profile.default
        effort = selection_effort(
            selected.choice(),
            fields.get("model_reasoning_effort", self.default_effort if same else None),
            self.profile.default,
            self.default_effort,
        )
        version = uid()
        started = time.monotonic()
        mkdir(self.preferences.parent)
        tmp = self.preferences.with_suffix("." + version)
        try:
            with tmp.open("x") as out:
                data = {"model": selected.default, "effort": effort, "version": version}
                if selected.mobile_approval is not None:
                    data["mobile_approval"] = selected.mobile_approval
                json.dump(data, out)
            tmp.replace(self.preferences)
        finally:
            tmp.unlink(missing_ok=True)
        self.default_effort, self.profile, self.preference_version = (
            effort,
            selected,
            version,
        )
        if "mobile_approval" in fields:
            self.configured_profile = replace(
                self.configured_profile, mobile_approval=selected.mobile_approval
            )
        diagnostics.flag("unchanged" if same else "changed")
        row = diagnostics.CURRENT.get()
        if row is not None:
            row["persistMs"] = int((time.monotonic() - started) * 1000)
            diagnostics.mark_model(selected, version, default_effort=effort)
        return {
            "status": "ok",
            "filePath": str(self.preferences),
            "version": version,
            "overriddenMetadata": None,
        }

    def attach(self, key, conn):
        self.listeners.setdefault(key, set()).add(conn)

    def disconnect(self, conn):
        self.temporary.disconnect(conn)
        session_ops.disconnect(self, conn)
        assets.disconnect(self, conn)
        library.disconnect(self, conn)
        host_ops.disconnect(self, conn)
        for key, clients in tuple(self.listeners.items()):
            clients.discard(conn)
            if not clients:
                del self.listeners[key]
        for owner, future in list(self.approvals.values()):
            if owner == conn and not future.done():
                future.set_result(False)

    async def notify(self, key, method, **params):
        listeners = tuple(self.listeners.get(key, ()))
        if method == "thread/section/changed":
            # Sidebar clients may only have listed threads, without attaching.
            listeners = tuple({id(c): c for c in (*listeners, *library.section_clients(self))}.values())
        if not listeners:
            return

        async def deliver(conn):
            try:
                await conn({"method": method, "params": params})
            except (OSError, RuntimeError, ValueError, TimeoutError):
                self.disconnect(conn)

        if len(listeners) == 1:
            await deliver(listeners[0])
        else:
            # Wait for this event before publishing the next, but don't
            # serialize the same event across independent live clients.
            await asyncio.gather(*(deliver(conn) for conn in listeners))

    def view(self, meta, include=False):
        key = meta["id"]
        turns = [history_page.project_phases(t) for t in self.store.turns(key)] if include else []
        active = self.active.get(key)
        if active and turns and turns[-1]["id"] == active.turn["id"]:
            turns[-1] = active.turn
        status = (
            active.status()
            if active
            else {"type": "systemError" if key in self.failed else "idle"}
        )
        result = {
            k: v for k, v in meta.items() if k != "queued" and not k.startswith("_")
        }
        result["recencyAt"] = (
            meta["updatedAt"] if meta.get("recencyAt") is None else meta["recencyAt"]
        )
        result["reasoningEffort"] = meta.get("_effort", meta.get("reasoningEffort"))
        for field in (
            "parentThreadId",
            "forkedFromId",
            "section",
            "sectionEnteredAt",
            "originator",
            "attachedToThreadId",
        ):
            result.setdefault(field, None)
        if not result.get("threadSource") and result.get("source") == "appServer":
            result["threadSource"] = "user"
        if not result.get("name") and result.get("historyMode") == "paginated":
            result["name"] = " ".join((result.get("preview") or "").split())[:100] or None
        view = dict(result, status=status, turns=turns)
        library.decorate(self, meta, view)
        return view

    def item_history(self, meta, params, *, reading=False):
        """Avoid decoding unrelated turns for single-turn hydration."""
        key, turn_id = meta["id"], params.get("turnId")
        query = params if reading else history_page.from_head(params, "item", key)
        if isinstance(turn_id, str) and turn_id:
            active = self.active.get(key)
            if active and active.turn["id"] == turn_id:
                turn = active.turn
            else:
                saved = self.store.turn(key, turn_id)
                turn = history_page.project_phases(saved) if saved else None
            cursor = query.get("cursor")
            if (reading or not cursor or isinstance(cursor, dict)
                    or (turn and any(i["id"] == cursor for i in turn["items"]))):
                return ([turn] if turn else []), query
            # Mobile reuses one inclusive, thread-wide head for older turns.
            # A stale or reversed cursor must still be resolved in global order.
            if turn and query is not params and query["sortDirection"] == "desc":
                if active:
                    latest = active.turn["items"]
                    head = latest[-1]["id"] if latest else None
                else:
                    _, head = self.store.history_head(key)
                if cursor == head:
                    return [turn], dict(query, cursor=None)
        return self.view(meta, True)["turns"], query

    async def release(self, key):
        self.touched.pop(key, None)
        backend = self.engines.pop(key, None)
        if backend:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(backend.close(), 8)

    async def reap(self):
        for key, stamp in list(self.touched.items()):
            if key not in self.active and time.monotonic() - stamp > self.cfg.idle:
                await self.release(key)

    async def close(self):
        self.closed = True
        await self.temporary.close()
        session_ops.disconnect(self, None)
        assets.disconnect(self, None)
        library.disconnect(self, None)
        host_ops.disconnect(self, None)
        await self.discovery.close()
        await asyncio.gather(
            *(r.interrupt() for r in list(self.active.values())), return_exceptions=True
        )
        await asyncio.gather(*(self.release(k) for k in list(self.engines)))
        self.store.close()

    async def engine(self, meta, native, profile):
        key = meta["id"]
        model, level = profile.route(meta)
        setting = execution_environment.read(HOME, profile.key)
        backend = self.engines.get(key)
        if backend is not None and (
            backend.ctx.options.get("_execution_environment") != setting
            or backend.ctx.model != model
            or (
                ADAPTERS[profile.kind].effort_at_launch
                and backend.ctx.options.get("_effort") != level
            )
        ):
            # Some native processes bind a specific model variant at launch.
            # Reopen only this worker with its original native conversation.
            await self.release(key)
        if key not in self.engines:
            state = HOME / "workers" / self.profile.key / "threads" / self.account / key
            if self.parent:
                state = temporary.state(self, mkdir(HOME / "workers" / self.profile.key / "tmp"))
                profile = temporary.profile_for_turn(profile, meta)
            generation = meta.get("_workerGeneration")
            if generation is not None:
                if (
                    not isinstance(generation, str)
                    or not generation
                    or "/" in generation
                ):
                    raise ValueError("Invalid worker generation")
                state = state / "sessions" / generation
            state = mkdir(state)
            profile = replace(profile, environment=setting)
            ctx = self.workspace.context(profile, meta, state, native)
            ctx.options = dict(ctx.options, label=self.profile.label, _execution_environment=setting)
            if self.parent:
                ctx.options["_temporary"] = True
            self.engines[key] = self.factory(ctx)
        options = self.engines[key].ctx.options
        if level is None:
            options.pop("_effort", None)
        else:
            options["_effort"] = level
        return self.engines[key]

    async def workspace_request(self, conn, method, params):
        if method == "command/exec" and params.get("streamStdoutStderr"):
            pid = params.get("processId")
            if not isinstance(pid, str) or not pid:
                raise ValueError()
            output = self.workspace.request(method, params)["stdout"]
            await conn(
                {
                    "method": "command/exec/outputDelta",
                    "params": {
                        "processId": pid,
                        "stream": "stdout",
                        "deltaBase64": base64.b64encode(output.encode()).decode(),
                        "capReached": False,
                    },
                }
            )
            return {"exitCode": 0, "stdout": "", "stderr": ""}
        return self.workspace.request(method, params)

    def approval_response(self, conn, message):
        rid = message.get("id")
        if not isinstance(rid, str):
            return
        pending = self.approvals.get(rid)
        if pending and pending[0] is conn and not pending[1].done():
            answer = message.get("result")
            pending[1].set_result(
                isinstance(answer, dict)
                and answer.get("decision") == "accept"
                and "error" not in message
            )

    async def handle(self, conn, message, *, trace=None):
        return await dispatch.handle(self, conn, message, trace)

    async def request(self, conn, method, p):
        # In-process callers have no reply channel to flush.
        async with dispatch.Delivery(self) as delivery:
            result = await self.dispatch(conn, method, p, delivery)
            if delivery.resume_notice:
                await conn(delivery.resume_notice)
            return result

    def list_threads(self, params):
        rows = self.store.list(bool(params.get("archived")))
        candidates = len(rows)

        # Only spawned agents have parent IDs. An ordinary fork is independent.
        for field in ("ancestorThreadId", "parentThreadId", "attachedToThreadId"):
            target = params.get(field)
            if target is None:
                continue
            if not isinstance(target, str) or not target:
                raise ValueError("Invalid relationship filter")
            if field != "ancestorThreadId":
                rows = [r for r in rows if r.get(field) == target]
                continue
            children = {}
            for r in (*rows, *self.store.list(not bool(params.get("archived")))):
                children.setdefault(r.get("parentThreadId"), []).append(r["id"])
            seen, todo = {target}, [target]
            while todo:
                for child in children.get(todo.pop(), ()):
                    if child not in seen:
                        seen.add(child)
                        todo.append(child)
            rows = [r for r in rows if r["id"] != target and r["id"] in seen]
        kinds = params.get("sourceKinds")
        if kinds is not None and (
            not isinstance(kinds, list) or any(not isinstance(k, str) for k in kinds)
        ):
            raise ValueError("Invalid source filter")
        if kinds:
            rows = [row for row in rows if row.get("source", "appServer") in kinds]

        def thread_ids(field):
            values = params.get(field)
            if values is None:
                return None
            if not isinstance(values, list) or len(values) > 100:
                raise ValueError()
            for value in values:
                if not isinstance(value, str):
                    raise TypeError()
                try:
                    uuid.UUID(value)
                except ValueError:
                    raise ValueError() from None
            return set(values)

        included = thread_ids("includedThreadIds")
        excluded = thread_ids("excludedThreadIds") or set()
        rows = [
            r
            for r in rows
            if (included is None or r["id"] in included) and r["id"] not in excluded
        ]
        if "sectionId" in params:
            section_id = params["sectionId"]
            if section_id is not None and not isinstance(section_id, str):
                raise TypeError()
        if (
            "projectId" in params
            and params["projectId"] is not None
            and not isinstance(params["projectId"], str)
        ):
            raise TypeError()
        if params.get("cwd"):
            cwd = params["cwd"]
            roots = set()
            for value in cwd if isinstance(cwd, list) else [cwd]:
                # The client may include paths from other hosts. Never probe
                # them. Match projectless aliases in the same namespace as start.
                if isinstance(value, str):
                    with contextlib.suppress(workspace.WorkspaceError):
                        roots.add(self.workspace.cwd(value, existing=False))
                        roots.add(
                            self.workspace.cwd(value, existing=False, stored=True)
                        )
            rows = [r for r in rows if r["cwd"] in roots]
        term = params.get("searchTerm")
        if term:
            if not isinstance(term, str):
                raise ValueError()
            rows = [
                r
                for r in rows
                if term.casefold() in ((r.get("name") or "") + r["preview"]).casefold()
            ]
        rows = [r for r in rows if library.thread_filter(self, params, r)]
        sort_key = params.get("sortKey")
        fields = {
            "created_at": "createdAt",
            "updated_at": "updatedAt",
            "recency_at": "recencyAt",
        }
        if sort_key == "section_position":
            rows.sort(key=lambda r: library.thread_sort_position(self, r), reverse=True)
        elif sort_key is not None:
            if sort_key not in fields:
                raise ValueError()
            field = fields[sort_key]
            rows.sort(
                key=lambda r: (
                    r.get(field) if r.get(field) is not None else r["updatedAt"]
                ),
                reverse=True,
            )
        direction = params.get("sortDirection")
        if direction not in (None, "asc", "desc"):
            raise ValueError()
        if direction == "asc" or (
            direction is None and sort_key == "section_position" and params.get("sectionId")
        ):
            rows.reverse()
        result = page([self.view(r) for r in rows], params)
        if result["data"]:
            # Reuse the anchor with the opposite direction to page backwards.
            result["backwardsCursor"] = result["data"][0]["id"]
        result["readStates"] = {
            thread["id"]: library.read_state(self, self.store.read(thread["id"])[0])
            for thread in result["data"]
        }
        diagnostics.thread_list(candidates, len(rows), len(result["data"]), params)
        return result

    async def dispatch(self, conn, method, p, delivery):
        if getattr(self, "temporary", None) and not self.parent:
            key = p.get("threadId")
            if isinstance(key, str) and key in self.temporary.sessions:
                return await self.temporary.route(self, conn, method, p, delivery)
            if (method in {"thread/start", "thread/fork"} and p.get("ephemeral") is True
                    and self.profile.kind == "pi"):
                await self.discovery.ready()
                return await self.temporary.create(self, conn, method, p, delivery)
        if method == "thread/list":
            library._track_connection(self, conn)
        if method in host_ops.METHODS:
            return await host_ops.handle(self, conn, method, p, delivery)
        if session_ops.is_busy(self, p.get("threadId")) and method in {
            "turn/start",
            "turn/steer",
            "thread/queue/add",
            "thread/queue/update",
            "thread/queue/start",
            "thread/queue/delete",
            "thread/queue/reorder",
        }:
            raise ValueError("Thread is busy")
        if host_ops.shell_busy(self, p.get("threadId")) and method in {
            "turn/start",
            "turn/steer",
            "thread/queue/add",
            "thread/queue/update",
            "thread/queue/start",
            "thread/queue/delete",
            "thread/queue/reorder",
        }:
            raise ValueError("Thread is busy")
        if assets.handles_upload(method, p):
            return await assets.handle(self, conn, method, p, delivery)
        if method in assets.METHODS:
            return await assets.handle(self, conn, method, p, delivery)
        if method in library.METHODS:
            return await library.handle(self, conn, method, p, delivery)
        if method in compat.METHODS:
            return await compat.handle(self, conn, method, p, delivery)
        if method in session_ops.METHODS:
            return await session_ops.handle(self, conn, method, p, delivery)
        if method == "thread/resume" and p.get("initialTurnsPage") is not None:
            # Reject malformed paging before discovery, preference persistence,
            # or listener attachment can change observable Host state.
            history_page.validate_turns_params(
                p["initialTurnsPage"], default_view="summary", allow_cursor=False
            )
        if method in {
            "config/read",
            "model/list",
            "collaborationMode/list",
            "config/value/write",
            "config/batchWrite",
            "thread/start",
            "thread/resume",
            "turn/start",
            "thread/settings/update",
            "thread/queue/start",
        }:
            started = time.monotonic()
            await self.discovery.ready()
            row = diagnostics.CURRENT.get()
            if row is not None:
                row["discoveryMs"] = int((time.monotonic() - started) * 1000)
                diagnostics.mark_model(
                    self.profile,
                    self.preference_version,
                    default_effort=self.default_effort,
                )
        profile = self.profile
        if method in workspace.METHODS:
            return await self.workspace_request(conn, method, p)
        if method in (
            "config/value/write",
            "config/batchWrite",
        ):
            return self.write_model_preferences(method, p)
        if method == "thread/list":
            return self.list_threads(p)
        if method == "thread/loaded/list":
            return page([k for k in self.engines if k not in self.temporary.sessions], p, key=lambda x: x)
        if method == "thread/start":
            prepared = library.prepare_start(self.parent or self, p)
            cwd = self.workspace.cwd(prepared.get("cwd"))
            meta = rpc.new_thread(profile, prepared, self.default_effort, cwd=cwd)
            if profile.mobile_approval is not None:
                meta["_mobileApproval"] = mobile_approval.parse(p, profile.mobile_approval)
            library.finish_start(self.parent or self, p, meta)
            if self.parent:
                meta.update(ephemeral=True, _tempReadOnly=p.get("permissions") == ":read-only"
                            or p.get("sandbox") == "read-only")
            diagnostics.mark_model(profile, self.preference_version, meta)
            self.store.new(meta)
            self.attach(meta["id"], conn)
            thread = self.view(meta)
            delivery.notify(meta["id"], "thread/started", thread=thread)
            return dict(thread=thread, **rpc.settings(meta, profile))
        if method not in dispatch.THREAD_METHODS:
            return rpc.basic(profile, method, p, self.status, self.default_effort)
        key = p.get("threadId")
        if not isinstance(key, str):
            raise TypeError()
        try:
            meta, native, archived = self.store.read(key)
        except ValueError:
            if method in ("thread/read", "thread/resume"):
                diagnostics.detail(lookup=self.temporary.lookup_miss(key))
            raise
        diagnostics.mark_model(profile, self.preference_version, meta)
        if method in {
            "thread/resume",
            "turn/start",
            "turn/settings/update",
            "thread/settings/update",
            "thread/queue/start",
        }:
            item = profile.choice(meta["model"])
            meta["model"] = item.id
            meta["modelProvider"] = profile.model_provider
            if meta.get("_effort") not in item.efforts:
                meta["_effort"] = (
                    self.default_effort
                    if item.id == profile.default
                    else item.default_effort
                )
        if (
            p.get("cwd")
            and self.workspace.cwd(p["cwd"], stored=p["cwd"] == meta["cwd"])
            != meta["cwd"]
        ):
            raise ValueError("Start another thread to change directory")
        run = self.active.get(key)
        if method.startswith("thread/queue/"):
            return queue_request(
                self,
                meta,
                native,
                archived,
                conn,
                method.rsplit("/", 1)[1],
                p,
                delivery,
            )
        if method == "thread/unsubscribe":
            self.listeners.get(key, set()).discard(conn)
            return {"status": "unsubscribed"}
        if method in {"thread/read", "thread/resume"}:
            if p.get("history") or p.get("path"):
                raise ValueError()
            if method == "thread/resume":
                previous = (meta["model"], meta["_effort"])
                rpc.apply_model_settings(
                    profile, meta, p, native=native, running=bool(run)
                )
                if (meta["model"], meta["_effort"]) != previous:
                    self.store.save(meta)
                diagnostics.mark_model(profile, self.preference_version, meta)
            include = (
                p.get("includeTurns", False)
                if method == "thread/read"
                else not p.get("excludeTurns")
            )
            thread = self.view(meta, include)
            response = {"thread": thread, "readState": library.read_state(self, meta)}
            joining = conn not in self.listeners.get(key, ())
            self.attach(key, conn)
            usage.replay(self, meta, delivery)
            if method == "thread/resume":
                response.update(rpc.settings(meta, profile))
                if meta.get("historyMode") == "paginated" or p.get("initialTurnsPage") is not None:
                    if run:
                        latest = run.turn["items"]
                        head = run.turn["id"], latest[-1]["id"] if latest else None
                    else:
                        head = self.store.history_head(key)
                    response.update(history_page.resume_head(key, *head))
                    if not run:
                        response["itemsRevision"] = self.store.items_revision(key)
                initial = p.get("initialTurnsPage")
                if initial is not None:
                    response.update(
                        initialTurnsPage=history_page.with_reverse_cursor(history_page.turns_page(
                            thread["turns"]
                            if include
                            else self.view(meta, True)["turns"],
                            initial,
                            default_view="summary",
                            allow_cursor=False,
                        ), "turn", key),
                    )
                if joining and run and not include:
                    answer = run.resume_answer()
                    initial_rows = response.get("initialTurnsPage", {}).get("data", [])
                    if answer and not any(i["id"] == answer["id"] for t in initial_rows for i in t["items"]):
                        delivery.resume_notice = dict(method="item/started", params=dict(
                            threadId=key, turnId=run.turn["id"], item=answer, startedAtMs=run.answer_started))
            return response
        if method == "thread/turns/list":
            turns = self.view(meta, True)["turns"]
            params = history_page.from_head(p, "turn", key)
            inclusive = params is not p
            cursor = p.get("cursor")
            if not inclusive and cursor and (not isinstance(cursor, str) or len(cursor) != 36):
                decoded = library.decode_turn_cursor(key, cursor)
                params = dict(
                    p,
                    sortDirection="asc",
                    _inclusiveItemId=decoded["itemId"],
                )
            result = history_page.turns_page(turns, params, inclusive=inclusive)
            if not run and params.get("itemsView") == "notLoaded":
                result["itemsRevision"] = self.store.items_revision(key)
            return history_page.with_reverse_cursor(result, "turn", key)
        if method in {"thread/items/list", "thread/items/read"}:
            turns, params = self.item_history(meta, p, reading=method == "thread/items/read")
            if method == "thread/items/read":
                return history_page.read_items(turns, p)
            rows = [
                history_page.item_entry(t["id"], item)
                for t in turns
                for item in t["items"]
            ]
            if params.get("sortDirection") == "desc":
                rows.reverse()
            turn_id = p.get("turnId")
            result = page(
                rows, params, key=lambda r: r["item"]["id"], inclusive=params is not p,
                select=(lambda r: r["turnId"] == turn_id) if turn_id is not None else None,
            )
            return history_page.with_reverse_cursor(result, "item", key)
        if method in {"thread/archive", "thread/unarchive"}:
            if run:
                raise ValueError("Thread is busy")
            self.store.archive(key, method == "thread/archive")
            await self.release(key)
            delivery.notify(key, method + "d", threadId=key)
            return {} if method.endswith("/archive") else {"thread": self.view(meta)}
        if method == "thread/name/set":
            meta["name"] = str(p["name"]).strip()[:140]
            self.store.save(meta)
            delivery.notify(
                key, "thread/name/updated", threadId=key, threadName=meta["name"]
            )
            return {}
        if method in {"thread/settings/update", "turn/start"}:
            if archived:
                raise ValueError("Thread is archived")
            if method == "turn/start":
                return start_turn(self, meta, native, conn, p, delivery)
            if profile.mobile_approval is None:
                rpc.validate_settings_change(p)
            else:
                meta["_mobileApproval"] = mobile_approval.parse(
                    p, mobile_approval.selected(profile, meta)
                )
            rpc.apply_model_settings(profile, meta, p, native=native, running=bool(run))
            diagnostics.mark_model(profile, self.preference_version, meta)
            self.store.save(meta)
            if run and profile.mobile_approval is not None:
                # Future commands use the new selection. Never answer an
                # already pending request on behalf of the user.
                run.meta["_mobileApproval"] = meta["_mobileApproval"]
            self.attach(key, conn)
            delivery.notify(
                key,
                "thread/settings/updated",
                threadId=key,
                threadSettings=rpc.thread_settings(meta, profile),
            )
            return {}
        if method == "turn/settings/update":
            return rpc.turn_settings(profile, run, p)
        if method in {"turn/interrupt", "turn/steer"}:
            if (
                not run
                or (p.get("turnId") or p.get("expectedTurnId")) != run.turn["id"]
            ):
                raise ValueError("Turn is not active")
            if method == "turn/interrupt":
                await run.interrupt()
                return {}
            prepared = assets.prepare_input(self, meta, p)
            client = client_id(prepared)
            files = prepared.get("_agw_attachment_files", [])
            await run.steer(
                rpc.text_input(prepared),
                client,
                files,
                prepared.get("_agw_prompt_suffix", ""),
            )
            attachment_client = prepared.get("_agw_attachment_client_id") or client
            if files and attachment_client:
                assets.commit_turn_refs(self, key, attachment_client, files)
            return {"turnId": run.turn["id"]}
        raise NotImplementedError
