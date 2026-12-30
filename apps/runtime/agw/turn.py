"""One accepted turn: worker execution, approvals and durable completion."""

import asyncio
import contextlib
import sqlite3
import time
from types import SimpleNamespace

from .api_paths import MODEL_BASE
from . import mobile_approval
from . import config, history_page, session_archive
from . import protocol as rpc
from .diagnostics import CURRENT
from .backend import LoginRequired, ModelRequestError, FreehandTurnError
from .journal import TIMINGS
from .store import ms, uid
from .tool_cards import PiCall, ToolCard


class TextDelivery:
    """One ordered writer per turn. Merge only while the previous send is busy."""

    LIMIT = 16 * 1024  # characters, not an unbounded queue of token events

    def __init__(self, event):
        self.event = event
        self.writer = None
        self.emitted_id = None
        self.emitted_length = 0
        self.pending = []
        self.size = 0

    async def _write(self, item, delta):
        while True:
            # The subscriber set is captured synchronously on entry to notify.
            if self.emitted_id != item:
                self.emitted_id, self.emitted_length = item, 0
            self.emitted_length += len(delta)
            await self.event("item/agentMessage/delta", itemId=item, delta=delta)
            if not self.pending:
                return
            delta = "".join(self.pending)
            self.pending.clear()
            self.size = 0

    async def push(self, item, delta):
        if self.writer and (self.writer.done() or self.size + len(delta) > self.LIMIT):
            await self.flush()
        if self.writer:
            self.pending.append(delta)
            self.size += len(delta)
        else:
            self.writer = asyncio.create_task(self._write(item, delta))
            # Send the first chunk immediately, with no batching timer.
            await asyncio.sleep(0)

    async def flush(self):
        writer = self.writer
        if writer:
            try:
                await asyncio.shield(writer)
            finally:
                if writer.done() and self.writer is writer:
                    self.writer = None

    async def cancel(self):
        if self.writer:
            self.writer.cancel()
            await asyncio.gather(self.writer, return_exceptions=True)
            self.writer = None
        self.pending.clear()
        self.size = 0


class OutputLimit(RuntimeError):
    pass


class Turn:
    def __init__(self, host, meta, native, conn, prompt, client=None):
        self.h = host
        self.diagnostic = CURRENT.get()
        # Pin the exact model map accepted for this turn until its worker starts.
        self.profile = host.profile
        self.meta = meta
        self.key = meta["id"]
        self.native = native
        self.conn = conn
        self.prompt = prompt
        self.attachment_files = []
        self.prompt_suffix = ""
        goal = meta.get("goal")
        if isinstance(goal, dict) and goal.get("status") == "active":
            from .session_ops import goal_identity

            self.active_goal = goal_identity(goal)
        else:
            self.active_goal = None
        self.started = ms()
        self.origin = time.monotonic_ns()
        self.execution_started = None
        self.timings = {}
        self.first_text = True
        self.first_event = True
        self.session_reported = False
        self.turn = dict(
            id=uid(),
            # Store the accepted input in the admission transaction, even
            # if the reply channel closes before the first native event.
            items=[rpc.user_item(prompt, client)],
            itemsView="full",
            status="inProgress",
            startedAt=self.started // 1000,
            error=None,
        )
        self.ids = dict(threadId=self.key, turnId=self.turn["id"])
        self.backend = None
        self.answer = None
        self.text_delivery = TextDelivery(self.event)
        self.live_summary = None
        self.live_summary_left = 64 * 1024  # characters per turn, across tool rounds
        self.summary_delivery = TextDelivery(self.summary_delta)
        self.tools = {}
        self.tracked_tools = {}
        self.task = None
        self.cancelled = False
        self.saved = 0
        self.bytes = 0
        self.waiting = 0
        self.last_status = None
        self.client_ids = {client} if client else set()
        self.deadline = None
        self.failure_reason = None
        self.model_failure = None
        self.on_cooldown = False
        self.archive = None
        self.archive_generation = None
        self.archive_outputs = {}
        self.archive_size = 0
        self.archive_parts = 0
        self.archive_overflow = False
        # Snapshot the generation at admission, before the worker can run.
        with contextlib.suppress(Exception):
            candidate = session_archive.SessionArchive(config.HOME, host.account)
            generation = None if meta.get("ephemeral") else candidate.generation()
            if generation:
                self.archive, self.archive_generation = candidate, generation
        self.archive_meta = {
            k: meta.get(k)
            for k in ("id", "name", "model", "modelProvider", "_effort", "cwd")
        }
        self.silence = getattr(host.cfg, "worker_silence", 600)

    def activity(self):
        if self.deadline is not None and not self.deadline.expired():
            # An approval has its own timeout. Do not cut it short because
            # the agent is waiting for a decision on the phone.
            now = asyncio.get_running_loop().time()
            self.deadline.reschedule(None if self.waiting else now + self.silence)

    def timing(self, event):
        if not isinstance(event, str) or event not in TIMINGS:
            return
        elapsed = (time.monotonic_ns() - self.origin) // 1_000_000
        self.timings.setdefault(event, elapsed)
        if self.h.on_timing:
            # A reused worker can report a stage from a prior task's context.
            token = CURRENT.set(self.diagnostic)
            try:
                with contextlib.suppress(Exception):
                    self.h.on_timing(self.h.profile.key, event, elapsed)
            finally:
                CURRENT.reset(token)

    def start_view(self):
        # Start responses are snapshots. Clients receive items separately.
        return dict(self.turn, items=[], itemsView="notLoaded")

    def resume_answer(self):
        # Pending chunks will still reach the new listener via normal deltas.
        answer = self.answer
        if answer is None or answer["phase"] is not None:
            return None
        writer = self.text_delivery
        length = writer.emitted_length if writer.emitted_id == answer["id"] else 0
        return dict(answer, text=answer["text"][:length])

    def status(self):
        if self.turn["status"] == "failed":
            return {"type": "systemError"}
        if self.turn["status"] != "inProgress":
            return {"type": "idle"}
        flags = ["waitingOnApproval"] if self.waiting else []
        return {"type": "active", "activeFlags": flags}

    async def publish_status(self):
        current = self.status()
        if current != self.last_status:
            self.last_status = current
            await self.h.notify(
                self.key, "thread/status/changed", threadId=self.key, status=current
            )

    async def event(self, method, **props):
        await self.h.notify(self.key, method, **self.ids, **props)

    async def begin(self, item):
        self.turn["items"].append(item)
        started = item["startedAtMs"] = ms()
        if item is self.answer:
            self.answer_started = started
        await self.event("item/started", item=dict(item), startedAtMs=started)

    async def complete(self, item):
        item["completedAtMs"] = max(ms(), item.get("startedAtMs", 0))
        await self.event("item/completed", item=item, completedAtMs=item["completedAtMs"])

    async def steer(self, text, client, attachment_files=(), prompt_suffix=""):
        if client and client in self.client_ids:
            return
        if not self.backend or "steer" not in self.backend.capabilities:
            raise ValueError("Active steering unavailable")
        if client:
            self.client_ids.add(client)
        try:
            options = self.backend.ctx.options
            previous_refs = options.get("_agw_attachment_files")
            if attachment_files:
                options["_agw_attachment_files"] = list(attachment_files)
            try:
                await self.backend.steer(text + prompt_suffix)
            finally:
                if attachment_files:
                    if previous_refs is None:
                        options.pop("_agw_attachment_files", None)
                    else:
                        options["_agw_attachment_files"] = previous_refs
        except (Exception, asyncio.CancelledError):
            self.client_ids.discard(client)
            raise
        await self.end_answer("commentary")
        item = rpc.user_item(text, client)
        await self.begin(item)
        await self.complete(item)
        self.h.store.save_turn(self.turn)

    async def summary_delta(self, _method, *, itemId, delta):
        await self.event(
            "item/reasoning/summaryTextDelta", itemId=itemId, summaryIndex=0, delta=delta
        )

    async def push_summary(self, delta):
        # Dedicated opt-in stream. Never pass through arbitrary progress, signatures,
        # redacted blocks, history, or inference prompts to the remote client.
        if (getattr(self.profile, "options", {}).get("live_reasoning") is not True
                or not isinstance(delta, str) or not delta or not self.live_summary_left):
            return
        chunk = delta[:self.live_summary_left]
        self.live_summary_left -= len(chunk)
        if not self.live_summary_left:
            chunk += "\n…"
        if self.live_summary is None:
            await self.end_answer("commentary")
            ident = uid()
            self.live_summary = (ident, [])
            # Do not use begin(): it adds the item to the persisted turn.
            self.summary_started = ms()
            await self.event("item/started", startedAtMs=self.summary_started,
                             item=dict(id=ident, type="reasoning", summary=[], content=[],
                                       startedAtMs=self.summary_started))
            await self.event("item/reasoning/summaryPartAdded", itemId=ident, summaryIndex=0)
        ident, chunks = self.live_summary
        chunks.append(chunk)
        await self.summary_delivery.push(ident, chunk)

    async def end_summary(self, *, redacted=False, finished=True):
        if self.live_summary is None:
            return
        ident, chunks = self.live_summary
        await self.summary_delivery.flush()
        self.live_summary = None
        text = "" if redacted else "".join(chunks)
        item = dict(type="reasoning", id=ident, summary=[text] if text else [], content=[],
                    startedAtMs=self.summary_started)
        # Reuse the visible item and ID. Never copy provider payloads into history.
        if (finished and text.strip() and not self.meta.get("ephemeral")
                and self.profile.options.get("persist_visible_summaries") is True
                and self.profile.kind == "pi"):
            self.turn["items"].append(item)
        await self.complete(item)

    async def end_answer(self, phase="final_answer"):
        # Streaming providers may decide to call a tool after emitting text.
        # Leave the phase unset at start and classify only at the boundary.
        if self.answer is not None:
            await self.text_delivery.flush()
            self.answer["phase"] = phase
            await self.complete(self.answer)
            self.answer = None

    def archive_delta(self, item_id, text, replace=False):
        if not self.archive or self.archive_overflow:
            return
        try:
            encoded_size = len(text.encode())
        except UnicodeError:
            self.archive_overflow = True
            self.archive_outputs.clear()
            return
        parts = self.archive_outputs.setdefault(item_id, [])
        if replace:
            self.archive_size -= sum(len(x.encode()) for x in parts)
            self.archive_parts -= len(parts)
            parts.clear()
        self.archive_size += encoded_size
        self.archive_parts += 1
        if (
            self.archive_size > session_archive.MAX_ROW_BYTES
            or self.archive_parts > 65536
        ):
            self.archive_overflow = True
            self.archive_outputs.clear()
            return
        parts.append(text)

    async def emit(self, ev):
        if self.cancelled:
            raise asyncio.CancelledError
        typ = ev["type"]
        if typ == "usage":
            self.activity()
            from . import usage

            latest, _, _ = self.h.store.read(self.key)
            value = usage.update(latest.get("_tokenUsage"), ev.get("usage"), ev.get("window"))
            if value:
                latest.update(_tokenUsage=value, _usageTurn=self.turn["id"], _usageModel=self.meta["model"])
                self.h.store.save(latest)
                await self.event(usage.NOTICE, tokenUsage=value)
            return
        if typ == "timing":
            self.timing(ev.get("stage"))
            return
        if typ == "request_id":
            request_id = ev.get("requestId")
            callback = getattr(self.h, "on_request_id", None)
            if callable(callback) and isinstance(request_id, str):
                callback(self.h.profile.key, self.key, self.turn["id"], request_id)
            return
        if typ in (
            "session",
            "text",
            "progress",
            "summary_delta",
            "tool_start",
            "tool_update",
            "tool_delta",
            "tool_end",
        ):
            if self.first_event:
                self.first_event = False
                self.timing("worker/firstEvent")
            self.activity()
        if typ == "session":
            if self.meta.get("ephemeral"):
                return
            sid = ev.get("id")
            if not isinstance(sid, str) or not sid or len(sid) > 4096:
                raise ValueError("Invalid session")
            if not self.session_reported:
                self.session_reported = True
                self.timing("worker/sessionBound")
            if self.native != sid:
                self.h.store.set_native(self.key, sid)
                self.native = sid
            self.backend.ctx.session_id = sid
            return
        if typ == "summary_delta":
            await self.push_summary(ev.get("delta"))
            return
        if typ in ("summary_end", "text", "tool_start", "tool_update", "tool_delta", "tool_end"):
            await self.end_summary(redacted=typ == "summary_end" and ev.get("redacted"))
            if typ == "summary_end":
                return
        if typ == "progress":
            return
        self.bytes += len(str(ev).encode())
        if self.bytes > 3_000_000:
            raise OutputLimit("Output limit")
        key = str(ev.get("id", ""))
        if typ == "text" and ev.get("delta"):
            if self.first_text:
                self.first_text = False
                self.timing("worker/firstText")
            if self.answer is None:
                self.answer = dict(
                    type="agentMessage", id=uid(), text="", phase=None
                )
                await self.begin(self.answer)
            delta = str(ev["delta"])
            self.answer["text"] += delta
            await self.text_delivery.push(self.answer["id"], delta)
        elif typ in ("tool_start", "tool_update") and key in self.tools:
            self.tools[key].describe(ev)
        elif typ == "tool_start":
            await self.end_answer("commentary")
            cwd = self.meta["cwd"]
            context = getattr(self.backend, "ctx", None)
            name = ev.get("name")
            if isinstance(name, str) and (name == "codemode" or name.startswith("mcp__")):
                group = ("codemode" if name == "codemode" else
                         "omni" if name.startswith("mcp__omni__") else "mcp")
                self.tracked_tools[key] = group
                self.timing(group + "/started")
            call = PiCall.from_name(name) if getattr(self.profile, "kind", None) == "pi" else None
            card = call or ToolCard(ev, cwd, getattr(context, "cwd", None) or cwd)
            self.tools[key] = card
            await self.begin(card.item)
        elif typ == "tool_delta" and key in self.tools:
            card = self.tools[key]
            item = card.item
            delta = str(ev.get("delta", ""))
            if not delta:
                return
            self.archive_delta(item["id"], delta)
            if isinstance(card, PiCall):
                # Partial snapshots are a fallback, never shell output deltas.
                card.partial = delta[-65536:]
                return
            item["aggregatedOutput"] = (item["aggregatedOutput"] + delta)[-65536:]
            await self.event(
                "item/commandExecution/outputDelta", itemId=item["id"], delta=delta
            )
        elif typ == "tool_end" and key in self.tools:
            card = self.tools.pop(key)
            if group := self.tracked_tools.pop(key, None):
                self.timing(group + ("/completed" if ev.get("ok") is True else "/failed"))
            if ev.get("output"):
                self.archive_delta(card.item["id"], str(ev["output"]), replace=True)
            await self.complete(card.finish(ev))
        if ms() - self.saved >= 500:
            self.h.store.save_turn(self.turn)
            self.saved = ms()

    async def approve(self, req):
        await self.end_summary()
        await self.text_delivery.flush()
        if self.cancelled or self.conn not in self.h.listeners.get(self.key, ()):
            return False
        command = str(req.get("command") or "")
        if not command or len(command) > 16384:
            return False
        if mobile_approval.permits(self.profile, self.meta, self.backend, command):
            return True
        rid = "agw-" + uid()
        future = asyncio.get_running_loop().create_future()
        self.h.approvals[rid] = (self.conn, future)
        self.waiting += 1
        self.activity()
        item = next(
            (
                card.item
                for card in reversed(self.tools.values())
                if card.matches(command)
            ),
            None,
        )
        own = item is None
        if own:
            item = dict(
                id=uid(),
                command=command,
                type="commandExecution",
                status="inProgress",
                commandActions=[],
                cwd=self.meta["cwd"],
            )
        try:
            if own:
                await self.begin(item)
            await self.publish_status()
            if future.done() or self.cancelled:
                return False
            params = dict(
                **self.ids,
                itemId=item["id"],
                startedAtMs=ms(),
                command=command,
                commandActions=[],
                cwd=self.meta["cwd"],
                reason=str(req.get("reason") or "Allow this operation once?")[:1000],
                availableDecisions=["accept", "decline"],
            )
            from .runtime import safe_approval_command

            details = vars(self.h).setdefault("approval_details", {})
            if safe_approval_command(command) and not any(
                ord(ch) < 32 or 0x202A <= ord(ch) <= 0x202E or 0x2066 <= ord(ch) <= 0x2069
                for ch in command
            ):
                details[rid] = (self.conn, dict(
                    **self.ids, approvalId=rid, command=command,
                    expiresAt=int(time.time() + self.h.cfg.approval),
                ))
            await self.conn(
                {
                    "id": rid,
                    "method": "item/commandExecution/requestApproval",
                    "params": params,
                }
            )
            accepted = await asyncio.wait_for(future, self.h.cfg.approval)
            self.timing("approval/accepted" if accepted else "approval/declined")
            return accepted
        except (TimeoutError, OSError, RuntimeError):
            self.timing("approval/unavailable")
            return False
        finally:
            getattr(self.h, "approval_details", {}).pop(rid, None)
            self.h.approvals.pop(rid, None)
            self.waiting -= 1
            self.activity()
            await self.h.notify(
                self.key, "serverRequest/resolved", threadId=self.key, requestId=rid
            )
            await self.publish_status()
            if own:
                item["status"] = (
                    "completed"
                    if future.done() and not future.cancelled() and future.result()
                    else "declined"
                )
                await self.complete(item)

    async def interrupt(self):
        self.cancelled = True
        if self.backend:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.backend.cancel(), 5)
        if self.task:
            if not self.task.done():
                self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            if self.h.active.get(self.key) is self:
                await self.finish("interrupted")

    async def prepare_worker(self):
        self.timing("worker/starting")
        try:
            self.h.model_cooldown.check(self.meta["model"])
        except ModelRequestError:
            self.on_cooldown = True
            self.timing("model/cooldown")
            raise
        before = self.h.engines.get(self.key)
        worker = await self.h.engine(self.meta, self.native, self.profile)
        if self.native and before is not worker:
            self.timing("worker/resumeRequested")
        self.timing("worker/reused" if before is worker else "worker/created")
        worker.ctx.on_stage = self.timing
        await worker.prepare(self.emit)
        self.timing("worker/prepared")
        return worker

    async def begin_turn(self):
        # Only overlap local startup with the opening notifications. The
        # accepted prompt never reaches run() until these have been sent.
        setup = asyncio.create_task(self.prepare_worker())
        try:
            await self.publish_status()
            # The desktop composer can still carry the local collaboration
            # mode when a remote thread is created. Publish the resolved pair
            # after turn admission, before the first worker output.
            if self.profile.kind == "pi":
                await self.h.notify(
                    self.key, "thread/settings/updated", threadId=self.key,
                    threadSettings=rpc.thread_settings(self.meta),
                )
            await self.h.notify(
                self.key, "turn/started", threadId=self.key, turn=self.start_view()
            )
            user = self.turn["items"][0]
            user["startedAtMs"] = self.started
            await self.event("item/started", item=dict(user), startedAtMs=self.started)
            await self.complete(user)
            self.backend = await setup
        finally:
            if not setup.done():
                setup.cancel()
            if self.backend is None:
                await asyncio.gather(setup, return_exceptions=True)

    async def execute(self, acknowledged):
        result = "failed"
        try:
            await acknowledged.wait()
            self.timing("turn/replyReleased")
            async with asyncio.timeout(self.silence) as deadline:
                self.deadline = deadline
                await self.begin_turn()
                self.timing("worker/running")
                self.execution_started = time.monotonic_ns()
                self.activity()
                from .session_ops import execution_prompt

                prompt_meta = self.meta
                if self.meta.get("ephemeral") or getattr(self.backend, "requires_public_history", False):
                    # This CLI cannot resume a native conversation in JSON
                    # mode. Build a bounded reference prompt from this
                    # thread's saved public turns instead; tool cards and
                    # approvals are excluded by session_ops.public_context.
                    from .session_ops import public_context

                    existing = self.meta.get("_executionContext")
                    if not (isinstance(existing, str) and existing):
                        prior = [
                            item
                            for item in self.h.store.turns(self.key)
                            if item.get("id") != self.turn.get("id")
                            and item.get("status") == "completed"
                        ]
                        context = public_context(prior, compact=True)
                        if context:
                            # Use a temporary projection for this call. The
                            # stored meta is not replaced by this snapshot.
                            prompt_meta = {**self.meta, "_executionContext": context}
                prompt = execution_prompt(prompt_meta, self.prompt)
                if self.prompt_suffix:
                    prompt += self.prompt_suffix
                options = self.backend.ctx.options
                previous_refs = options.get("_agw_attachment_files")
                if self.attachment_files:
                    options["_agw_attachment_files"] = self.attachment_files
                try:
                    await self.backend.run(prompt, self.emit, self.approve)
                finally:
                    if self.attachment_files:
                        if previous_refs is None:
                            options.pop("_agw_attachment_files", None)
                        else:
                            options["_agw_attachment_files"] = previous_refs
                self.timing("worker/returned")
                await self.text_delivery.flush()
            # Successful process exit alone does not give the client a reply.
            if any(
                i["type"] == "agentMessage" and i["text"].strip()
                for i in self.turn["items"]
            ):
                result = "completed"
            else:
                self.failure_reason = "No assistant reply"
                self.turn["error"] = {
                    "message": "The agent stopped without an answer. Review any tool activity before retrying."
                }
        except asyncio.CancelledError:
            result = "interrupted"
        except TimeoutError:
            self.failure_reason = "Worker timed out"
            self.turn["error"] = {
                "message": "The agent timed out. Check its login and worker on the Mac before retrying."
            }
        except OutputLimit:
            self.failure_reason = "Turn output limit exceeded"
            self.turn["error"] = {
                "message": "The gateway stopped this turn at its output limit. Request a smaller result or split the work."
            }
        except FreehandTurnError as exc:
            self.failure_reason = exc.reason
            self.model_failure = exc if exc.status else None
            self.turn["error"] = {"message": str(exc)}
        except ModelRequestError as exc:
            self.failure_reason = ModelRequestError.REASONS[exc.reason]
            self.model_failure = exc
            if not self.on_cooldown:
                self.h.model_cooldown.record(self.meta["model"], exc)
            self.turn["error"] = {"message": exc.user_message()}
        except LoginRequired:
            self.failure_reason = "Agent sign-in required"
            if ("arca_profile_id" in self.h.profile.options
                    or (self.h.profile.options.get("api_base") == MODEL_BASE
                        and self.h.profile.options.get("provider") in ("openai-chat", "openai-responses")
                        and "api_key_env" not in self.h.profile.options)):
                message = "Configure Model for this Freehand host in Remote, then start or resume the session again."
            else:
                message = f"{self.h.profile.label} requires sign-in on the Mac using its isolated gateway profile."
            self.turn["error"] = {"message": message}
        except sqlite3.Error:
            self.failure_reason = "Session storage unavailable"
            self.turn["error"] = {"message": "Could not save the turn on this host."}
        except Exception as exc:
            self.failure_reason = "Worker execution failed"
            self.turn["error"] = {
                "message": f"{self.h.profile.label} could not finish. Check its login, model and worker status ({type(exc).__name__})."
            }
        finally:
            self.deadline = None
            if not self.on_cooldown and (worker := self.h.engines.get(self.key)):
                # Never retain the previous prompt through a warm worker.
                worker.ctx.on_stage = None
            await self.finish("interrupted" if self.cancelled else result)

    async def finish(self, result):
        if self.h.active.get(self.key) is not self:
            return
        if result != "completed":
            # A locally paused request never touched the existing conversation.
            if not self.on_cooldown:
                await self.h.release(self.key)
            # The complete item below carries all text already accepted.
            await self.text_delivery.cancel()
        await self.end_summary(finished=result == "completed")
        await self.end_answer("final_answer" if result == "completed" else None)
        for card in self.tools.values():
            await self.complete(card.finish({"ok": False}))
        self.tools.clear()
        for group in self.tracked_tools.values():
            self.timing(group + "/interrupted")
        self.tracked_tools.clear()
        if result == "interrupted":
            self.failure_reason = None
            self.turn["error"] = None
        self.turn.update(
            status=result, completedAt=int(time.time()), durationMs=ms() - self.started
        )
        try:
            self.h.store.save_turn(self.turn)
            self.timing("turn/saved")
        except (sqlite3.Error, OSError, ValueError):
            # The admission row already holds the idempotency key. A storage
            # failure must never trigger another model run or leave a busy slot.
            self.failure_reason = "Session storage unavailable"
            self.turn.update(
                status="failed",
                error={"message": "Could not save the turn on this host."},
            )
            with contextlib.suppress(sqlite3.Error, OSError, ValueError):
                self.h.store.save_turn(self.turn)
        completed = max(self.started, ms())
        if self.turn["status"] == "failed":
            self.h.failed.add(self.key)
        else:
            self.h.failed.discard(self.key)
        if self.turn["status"] == "completed":
            from .session_ops import turn_succeeded

            turn_succeeded(
                self.h,
                self.meta,
                elapsed_ms=(
                    (time.monotonic_ns() - self.execution_started) // 1_000_000
                    if self.execution_started is not None
                    else 0
                ),
                active_goal=self.active_goal,
            )
        try:
            if self.h.on_turn_finished:
                self.h.on_turn_finished(
                    self.h.profile.key,
                    self.turn["status"],
                    self.turn["durationMs"],
                    reason=self.failure_reason,
                    timings=self.timings,
                    model_failure=self.model_failure if result == "failed" else None,
                )
            if self.turn["error"]:
                await self.event("error", error=self.turn["error"], willRetry=False)
            await self.publish_status()
            await self.h.notify(
                self.key, "turn/completed", threadId=self.key,
                turn=history_page.completion_view(self.meta, self.turn)
            )
        finally:
            try:
                if self.archive:
                    with contextlib.suppress(Exception):
                        profile = SimpleNamespace(
                            key=self.profile.key, kind=self.profile.kind
                        )
                        args = (
                            session_archive.snapshot(self.turn),
                            self.archive_meta,
                            profile,
                            self.archive.account,
                            self.started,
                            completed,
                        )
                        session_archive.submit(
                            self.archive,
                            self.archive_generation,
                            args,
                            self.archive_outputs,
                            self.archive_overflow,
                        )
                    self.archive = None
            finally:
                self.h.active.pop(self.key, None)
                if not self.on_cooldown:
                    self.h.touched[self.key] = time.monotonic()
