import {
  ArrowLeft, ArrowRight, ArrowUp, CircleDot, MessageSquare, Plus, Square, SquareCode, SquareTerminal, X,
} from "lucide-react";
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type KeyboardEvent } from "react";
import { buildPlan, buildRawPlan, preview as redactPlan, run, timeoutMs, type Preview, type ResponseData } from "./api";
import { ModelBrowser, ProviderBrowser, ProviderResponse, RequestPreview } from "./RequestDetails";
import { RequestSettings, type SettingsFocus } from "./RequestSettings";
import { WorkspaceHistory, WorkspaceNavigation, type ConnectionStatus } from "./WorkspaceNavigation";
import { parameterCatalog } from "./parameterCatalog";
import { applyParameters, configuredParameters, hasConfiguredInput, isSensitiveField, parameterScope, persistentParameters, secretField, usesStructuredInput } from "./parameters";
import {
  defaults, protocols, providerOf, selectProvider, type Mode, type ModelMessage, type Preset, type Session, type Settings, type Turn,
} from "./settings";

const namespace = "arca.web.";
const Reply = lazy(() => import("./Reply").then((module) => ({ default: module.Reply })));
const dockedQuery = "(min-width: 1180px)";

function watchDocked(onChange: () => void) {
  const media = window.matchMedia(dockedQuery);
  media.addEventListener("change", onChange);
  return () => media.removeEventListener("change", onChange);
}

function isDocked() {
  return window.matchMedia(dockedQuery).matches;
}

function load<T>(key: string, fallback: T): T {
  try { return (JSON.parse(localStorage.getItem(namespace + key) ?? "null") ?? fallback) as T; }
  catch { return fallback; }
}

function save<T>(key: string, value: T) {
  try { localStorage.setItem(namespace + key, JSON.stringify(value)); }
  catch { /* Browsers can disable storage or exhaust the quota. */ }
}

function safeSettings(settings: Settings): Settings {
  const cleanURL = (input: string) => {
    try {
      const absolute = /^https?:\/\//i.test(input);
      const url = new URL(input, "https://settings.invalid");
      url.username = "";
      url.password = "";
      for (const key of [...url.searchParams.keys()]) if (secretField.test(key)) url.searchParams.delete(key);
      return absolute ? url.toString() : url.pathname.replace(/%7Bmodel%7D/gi, "{model}") + url.search + url.hash;
    } catch { return ""; }
  };
  let extra = "";
  try {
    if (settings.extra.trim()) extra = JSON.stringify(
      JSON.parse(settings.extra), (key, value) => isSensitiveField(key, value) ? undefined : value, 2
    );
  } catch { /* Keep unfinished JSON in this tab. */ }

  return {
    ...settings, base: settings.base ? cleanURL(settings.base) : "", extra,
    parameters: persistentParameters(settings.parameters),
    path: cleanURL(settings.path), modelListPath: cleanURL(settings.modelListPath),
  };
}

function makeTitle(prompt: string) {
  const clean = prompt.trim().replace(/\s+/g, " ");
  const characters = Array.from(clean);
  return characters.length > 55 ? characters.slice(0, 54).join("") + "…" : clean;
}

const id = () => globalThis.crypto.randomUUID();

function readHistory(): Session[] {
  const rows = load<Session[]>("sessions", []);
  return Array.isArray(rows) ? rows.filter((row) => row && Array.isArray(row.turns)).map((session) => ({
    ...session,
    turns: session.turns.map((turn) => turn.status === "running" ? { ...turn, status: "stopped" } : turn),
  })) : [];
}

function credentialScope(settings: Settings) {
  try {
    const url = new URL(settings.base);
    if (url.protocol === "https:" && !url.username && !url.password && !url.hash) {
      const tenant = settings.provider === "infomaniak-ai-services" && url.hostname === "api.infomaniak.com" ?
        /^\/2\/ai\/\d+(?=\/|$)/.exec(url.pathname)?.[0] :
        settings.provider === "cloudflare-workers-ai" && url.hostname === "api.cloudflare.com" ?
          /^\/client\/v4\/accounts\/[a-f0-9]{32}(?=\/|$)/.exec(url.pathname)?.[0] : undefined;
      return settings.provider + "@" + url.origin + (tenant ?? "");
    }
  } catch { /* An unfinished endpoint is available in the tab only. */ }
}

type RawDraft = { enabled: boolean; body: string };
const emptyRawDraft: RawDraft = { enabled: false, body: "" };

type SidebarPage = { kind: "settings"; focus?: SettingsFocus } | { kind: "models" } | { kind: "providers" } |
  { kind: "preview"; preview: Preview; last: boolean; sample: boolean } | { kind: "response"; data: ResponseData };

const settingsPage = { kind: "settings" } as const;
const setupActions = {
  "needs-endpoint": { label: "Set base URL", message: "Enter the provider endpoint to prepare a request.", focus: "endpoint" },
  "needs-model": { label: "Set up a model", message: "Choose a provider and model to get started.", focus: "model" },
  "needs-key": { label: "Add API key", message: "Enter or unlock your provider key to send.", focus: "key" },
} as const;
const sidebarTitles = {
  settings: "Request Settings",
  providers: "Choose provider",
  models: "Browse models",
  preview: "Request Preview",
  response: "Provider response",
};

export function App() {
  const [settings, setSettings] = useState<Settings>(() => ({ ...defaults, ...load("settings", {}) }));
  const [providerSecrets, setProviderSecrets] = useState<Record<string, { key?: string; headers?: string }>>({});
  const [rawDrafts, setRawDrafts] = useState<Record<string, RawDraft>>({});
  const [pinned, setPinned] = useState<string[]>(() => load("pinned", []));
  const [presets, setPresets] = useState<Preset[]>(() => load("presets", []));
  const [sessions, setSessions] = useState<Session[]>(readHistory);
  const [active, setActive] = useState<Partial<Record<Mode, string>>>(() => load("active", {}));
  const [mode, setMode] = useState<Mode>(() => load<Mode>("mode", "Request") === "Chat" ? "Chat" : "Request");
  const [draft, setDraft] = useState("");
  const docked = useSyncExternalStore(watchDocked, isDocked);
  const [sidebar, setSidebar] = useState<SidebarPage | undefined>(() =>
    isDocked() && !load("settings", defaults).model ? settingsPage : undefined);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyQuery, setHistoryQuery] = useState("");
  const [running, setRunning] = useState(false);
  const [notice, setNotice] = useState("");
  const [wrap, setWrap] = useState(() => load("wrap", false));
  const [lastPlans, setLastPlans] = useState<Record<string, Preview>>({});
  const [latestResponse, setLatestResponse] = useState<{ turnId: string; data: ResponseData }>();
  const shell = useRef<HTMLDivElement>(null);
  const controller = useRef<AbortController | null>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const historyToggle = useRef<HTMLButtonElement>(null);
  const sidebarToggle = useRef<HTMLButtonElement>(null);
  const sidebarHeading = useRef<HTMLHeadingElement>(null);
  const sidebarOpener = useRef<HTMLElement | null>(null);
  const settingsLink = useRef<HTMLElement | null>(null);
  const sidebarKind = sidebar?.kind;
  const sidebarOpen = sidebar !== undefined;
  const visibleHistory = historyOpen && (docked || !sidebarOpen);
  const overlay = !docked && (visibleHistory || sidebarOpen);
  const previousKind = useRef(sidebarKind);

  const session = sessions.find((record) => record.id === active[mode] && record.mode === mode);
  const turns = session?.turns ?? [];
  const newest = turns.at(-1);
  const vaultScope = credentialScope(settings);
  const scope = vaultScope ?? settings.provider + "@";
  const secrets = providerSecrets[scope] ?? {};
  const apiKey = secrets.key ?? "";
  const customHeaders = secrets.headers ?? "";
  const provider = providerOf(settings.provider);
  const rawScope = parameterScope(settings);
  const interactionScope = JSON.stringify([rawScope, settings.path.split("?")[0], settings.model.trim()]);
  const rawDraft = rawDrafts[rawScope] ?? emptyRawDraft;
  const rawBody = mode === "Request" && rawDraft.enabled ? rawDraft.body : undefined;
  const rawEnabled = rawBody !== undefined;
  const configuredInput = useMemo(() => !rawEnabled && hasConfiguredInput(settings, mode), [settings, mode, rawEnabled]);
  const structuredInput = !rawEnabled && usesStructuredInput(settings, mode);
  const lastPlan = session ? lastPlans[session.id] : undefined;
  const hasModel = !!settings.model.trim() || rawEnabled || configuredInput;
  const hasCredentialInput = !!(apiKey.trim() || customHeaders.trim());
  const connectionStatus: ConnectionStatus = running ? "running" : !settings.base.trim() ? "needs-endpoint" :
    !hasModel ? "needs-model" : settings.auth === "api-key" && !hasCredentialInput ? "needs-key" : "configured";

  useEffect(() => save("settings", safeSettings(settings)), [settings]);
  useEffect(() => save("pinned", pinned), [pinned]);
  useEffect(() => save("presets", presets), [presets]);
  useEffect(() => save("wrap", wrap), [wrap]);
  useEffect(() => save("active", active), [active]);
  useEffect(() => save("mode", mode), [mode]);
  useEffect(() => {
    const viewport = window.visualViewport;
    const element = shell.current;
    if (!viewport || !element) return;
    const resize = () => {
      if (viewport.scale === 1 && viewport.height < window.innerHeight) {
        element.style.setProperty("--viewport-height", viewport.height + "px");
      } else {
        element.style.removeProperty("--viewport-height");
      }
    };
    resize();
    viewport.addEventListener("resize", resize);
    return () => viewport.removeEventListener("resize", resize);
  }, []);
  useEffect(() => {
    // Save completed turns as a bounded local history. Avoid a storage write for every streamed token.
    if (!running) save("sessions", sessions.slice(0, 60).map((record) => ({ ...record, turns: record.turns.slice(-80) })));
  }, [running, sessions]);
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(""), 5500);
    return () => window.clearTimeout(timer);
  }, [notice]);
  useEffect(() => { follow.current = true; }, [session?.id, mode]);
  useEffect(() => {
    const page = transcript.current;
    if (page?.clientHeight && follow.current) page.scrollTop = page.scrollHeight;
  }, [session?.id, newest?.text, newest?.reasoning, newest?.status, sidebarOpen]);
  useLayoutEffect(() => {
    const previous = previousKind.current;
    previousKind.current = sidebarKind;
    if (previous === sidebarKind) return;

    if (sidebarKind) {
      const backTarget = sidebarKind === "settings" ? settingsLink.current : null;
      (backTarget?.isConnected ? backTarget : sidebarHeading.current)?.focus({ preventScroll: true });
      if (sidebarKind === "settings") settingsLink.current = null;
    } else {
      const opener = sidebarOpener.current;
      if (docked || !historyOpen) (opener?.isConnected ? opener : sidebarToggle.current)?.focus({ preventScroll: true });
      sidebarOpener.current = null;
      settingsLink.current = null;
    }
  }, [sidebarKind, docked, historyOpen]);
  useEffect(() => {
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing || event.defaultPrevented) return;
      if (sidebarKind) setSidebar(sidebarKind === "settings" ? undefined : settingsPage);
      else if (visibleHistory) {
        setHistoryOpen(false);
        requestAnimationFrame(() => historyToggle.current?.focus({ preventScroll: true }));
      }
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [sidebarKind, visibleHistory]);

  const update = (patch: Partial<Settings>) => setSettings((prior) => ({ ...prior, ...patch }));
  const updateParameter = (path: string, value: string | null | undefined) => setSettings((current) => {
    const values = { ...configuredParameters(current) };
    if (value === undefined) delete values[path];
    else values[path] = value;
    return { ...current, parameters: { ...current.parameters, [parameterScope(current)]: values } };
  });
  const updateSecret = (patch: { key?: string; headers?: string }) => setProviderSecrets((prior) =>
    ({ ...prior, [scope]: { ...prior[scope], ...patch } }));

  function showSidebar(page: SidebarPage, trigger?: HTMLElement) {
    const active = trigger ?? document.activeElement;
    if (!sidebarKind) sidebarOpener.current = active instanceof HTMLElement && active !== document.body ? active : null;
    if (sidebarKind === "settings" && page.kind !== "settings" && active instanceof HTMLElement && active.closest("#request-sidebar")) {
      settingsLink.current = active;
    }
    if (!docked) setHistoryOpen(false);
    setSidebar(page);
  }

  const openSettings = (trigger?: HTMLElement) => showSidebar(settingsPage, trigger);
  const closeSidebar = () => setSidebar(undefined);
  const backToSettings = () => setSidebar(settingsPage);

  function openModel(trigger: HTMLButtonElement) {
    if (connectionStatus === "needs-endpoint") showSidebar({ kind: "settings", focus: "endpoint" }, trigger);
    else if (connectionStatus === "needs-key") showSidebar({ kind: "settings", focus: "key" }, trigger);
    else if (rawEnabled) showSidebar({ kind: "settings", focus: "raw" }, trigger);
    else if (settings.base && (settings.auth === "none" || hasCredentialInput)) showSidebar({ kind: "models" }, trigger);
    else openSettings(trigger);
  }

  function closeHistory() {
    setHistoryOpen(false);
    requestAnimationFrame(() => historyToggle.current?.focus({ preventScroll: true }));
  }

  function toggleHistory() {
    if (visibleHistory) closeHistory();
    else {
      if (!docked) closeSidebar();
      setHistoryOpen(true);
    }
  }

  function switchMode(next: Mode) {
    setMode(next);
    setNotice("");
  }

  function startSession(next: Mode) {
    setActive((value) => ({ ...value, [next]: undefined }));
    switchMode(next);
    setHistoryOpen(false);
    setDraft("");
    requestAnimationFrame(() => composer.current?.focus());
  }

  function openSession(record: Session) {
    setActive((value) => ({ ...value, [record.mode]: record.id }));
    switchMode(record.mode);
    if (!docked) closeHistory();
  }

  function context(): ModelMessage[] {
    return mode === "Chat"
      ? turns.filter((turn) => turn.status === "complete" && turn.text.trim()).flatMap((turn) => [
        { role: "user" as const, content: turn.prompt },
        { role: "assistant" as const, content: turn.text },
      ]) : [];
  }

  function updateRawDraft(patch: Partial<RawDraft>) {
    setRawDrafts((current) => ({ ...current, [rawScope]: { ...(current[rawScope] ?? emptyRawDraft), ...patch } }));
  }

  function prepareRequest(message: string, previewOnly: boolean) {
    if (rawBody !== undefined) return buildRawPlan(settings, apiKey, customHeaders, rawBody, previewOnly);
    const messages: ModelMessage[] = structuredInput || !message.trim() ? [] :
      [...context(), { role: "user", content: message }];
    const priorChatTurn = mode === "Chat" && turns.filter((turn) => turn.status === "complete" && turn.text.trim()).at(-1);
    const interaction = priorChatTurn ? priorChatTurn.interaction : undefined;
    return buildPlan(settings, apiKey, customHeaders, messages, previewOnly, mode,
      interaction?.scope === interactionScope ? interaction.id : undefined);
  }

  function canSend(message: string) {
    return rawBody !== undefined ? !!rawBody.trim() : !!message.trim() || configuredInput;
  }

  function requestPreview(trigger: HTMLButtonElement) {
    try {
      const sample = !rawEnabled && !draft.trim() && !configuredInput;
      const plan = prepareRequest(sample ? "Hello." : draft, true);
      showSidebar({ kind: "preview", preview: redactPlan(plan), last: false, sample }, trigger);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not build the request.");
      openSettings(trigger);
    }
  }

  async function send(message = draft, trigger?: HTMLElement) {
    if (!canSend(message) || controller.current) return;
    let plan;
    try { plan = prepareRequest(message, false); }
    catch (error) {
      setNotice(error instanceof Error ? error.message : "Check Request Settings.");
      openSettings(trigger);
      return;
    }

    const abort = new AbortController();
    controller.current = abort;
    const started = performance.now();
    let timedOut = false;
    let firstText: number | undefined;
    const timer = window.setTimeout(() => { timedOut = true; abort.abort(); }, timeoutMs(settings));
    const now = Date.now();
    const prompt = rawEnabled ? "Raw request" : structuredInput ? "Structured input" : message.trim() ? message : "Configured request";
    const record: Session = mode === "Chat" && session
      ? session : { id: id(), mode, title: makeTitle(prompt), updated: now, turns: [] };
    const turn: Turn = {
      id: id(), prompt, configuredInput: rawEnabled || structuredInput || !message.trim(), text: "", reasoning: "", status: "running",
      provider: settings.provider, model: rawEnabled && !settings.path.includes("{model}") ? "Raw JSON" :
        settings.model.trim() || "Saved prompt", created: now,
    };
    setSessions((prior) => [{ ...record, updated: now, turns: [...record.turns, turn] },
      ...prior.filter((other) => other.id !== record.id)].slice(0, 60));
    setActive((prior) => ({ ...prior, [mode]: record.id }));
    setLastPlans((prior) => ({ ...prior, [record.id]: redactPlan(plan) }));
    setRunning(true);
    setDraft("");
    setNotice("");
    follow.current = true;

    const patch = (changes: Partial<Turn>) => setSessions((prior) => prior.map((item) => item.id === record.id
      ? { ...item, turns: item.turns.map((value) => value.id === turn.id ? { ...value, ...changes } : value) }
      : item));
    try {
      const { data, interactionId, ...result } = await run(plan, settings.protocol, abort.signal, ({ text, reasoning, usage }) => {
        if (firstText === undefined && text) firstText = (performance.now() - started) / 1000;
        patch({ text, reasoning, usage });
      });
      setLatestResponse({ turnId: turn.id, data });
      patch({
        ...result,
        interaction: interactionId && plan.rememberInteraction ? { id: interactionId, scope: interactionScope } : undefined,
        status: abort.signal.aborted ? "stopped" : "complete",
        elapsed: (performance.now() - started) / 1000, firstText,
      });
    } catch (error) {
      const rawError = error instanceof Error ? error.message : "The request failed.";
      const sensitive = [apiKey, ...[...plan.headers.entries()]
        .filter(([name]) => /authorization|key|token|secret/i.test(name)).map(([, value]) => value)].filter(Boolean);
      const message = sensitive.reduce((text, value) => text.split(value).join("[Redacted]"), rawError);
      patch({
        status: abort.signal.aborted && !timedOut ? "stopped" : "error",
        error: timedOut ? "The request timed out." : abort.signal.aborted ? undefined : message,
        elapsed: (performance.now() - started) / 1000, firstText,
      });
    } finally {
      window.clearTimeout(timer);
      controller.current = null;
      setRunning(false);
    }
  }

  function sendWithKeyboard(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      void send();
    }
  }

  function savePreset(name: string) {
    try { applyParameters(settings, mode, {}); }
    catch (error) {
      setNotice(error instanceof Error ? error.message : "Check the request parameters.");
      return false;
    }
    const snapshot = safeSettings({
      ...settings, parameters: { [parameterScope(settings)]: configuredParameters(settings) },
    });
    const preset: Preset = { id: id(), name, settings: snapshot };
    setPresets((prior) => [preset, ...prior.filter((item) => item.name !== name)].slice(0, 36));
    setNotice("Preset saved.");
    return true;
  }

  const noticeContent = notice && <>
    <CircleDot size={16} /><span>{notice}</span>
    <button type="button" className="icon-button subtle-button" aria-label="Dismiss notice" onClick={() => setNotice("")}><X size={16} /></button>
  </>;

  const modelTitle = rawEnabled ? "Raw JSON" : settings.model.trim() || (configuredInput ? "Configured request" : "Select model");
  const newLabel = mode === "Request" ? "New request" : "New chat";
  const setup = connectionStatus === "configured" || connectionStatus === "running" ? undefined : setupActions[connectionStatus];
  const emptyMessage = setup?.message ?? (rawEnabled ? "Edit the JSON body before sending it to the provider."
    : mode === "Request" ? "Run a single prompt and inspect the API response." : "Send a message to start a conversation.");

  return <div className="app-shell" ref={shell} data-history={visibleHistory} data-sidebar={sidebarOpen} data-docked={docked}>
    <WorkspaceNavigation mode={mode} provider={settings.provider} modelTitle={modelTitle}
      modelDetail={provider.name + " · " + protocols[settings.protocol]} connectionStatus={connectionStatus}
      historyOpen={visibleHistory} settingsOpen={sidebarOpen} inert={overlay} historyToggle={historyToggle} settingsToggle={sidebarToggle}
      changeMode={switchMode} openModel={openModel} toggleHistory={toggleHistory}
      toggleSettings={sidebarKind === "settings" ? closeSidebar : openSettings} />
    {visibleHistory && <WorkspaceHistory sessions={sessions} selected={session?.id} query={historyQuery}
      changeQuery={setHistoryQuery} openSession={openSession} newChat={() => startSession("Chat")} close={closeHistory} />}
    <main className="workbench" data-mode={mode} data-empty={!turns.length} inert={overlay}>
      {turns.length > 0 && <header className="workspace-heading">
        <h1 title={session?.title}>{mode === "Chat" ? session?.title ?? "Chat" : "Request"}</h1>
        <button type="button" className="button outlined new-session" onClick={() => startSession(mode)}>
          <Plus size={18} /> <span>{newLabel}</span>
        </button>
      </header>}
      <div className="transcript" ref={transcript} onScroll={(event) => {
        const page = event.currentTarget;
        follow.current = page.scrollHeight - page.clientHeight - page.scrollTop < 130;
      }}>
        <div className="reading-column">
          {turns.length > 0 ? <Suspense fallback={<p className="muted">Opening response…</p>}>
            {turns.map((turn) => <Reply key={turn.id} turn={turn} mode={mode}
              inspect={turn.id === latestResponse?.turnId
                ? (trigger) => showSidebar({ kind: "response", data: latestResponse.data }, trigger) : undefined}
              retry={turn.id === newest?.id && !running && !rawEnabled && !turn.configuredInput ? () => void send(turn.prompt) : undefined} />)}
          </Suspense> :
            <section className="empty">
              <div className="empty-symbol" aria-hidden>{mode === "Request" ? <SquareTerminal size={29} /> : <MessageSquare size={29} />}</div>
              <h1>{newLabel}</h1>
              <p>{emptyMessage}</p>
              {setup && <button type="button" className="button outlined"
                onClick={(event) => showSidebar({ kind: "settings", focus: setup.focus }, event.currentTarget)}>
                {setup.label} <ArrowRight size={16} />
              </button>}
            </section>}
        </div>
      </div>

      <form className="composer-wrap" onSubmit={(event) => {
        event.preventDefault();
        const trigger = event.nativeEvent.submitter;
        void send(draft, trigger instanceof HTMLElement ? trigger : undefined);
      }}>
        <div className="composer">
          {rawEnabled || structuredInput
            ? <button type="button" className="configured-input"
              onClick={(event) => showSidebar({ kind: "settings", focus: rawEnabled ? "raw" : "structured" }, event.currentTarget)}>
              <SquareCode size={18} /> {rawEnabled ? "Edit raw body" : "Edit structured input"} <ArrowRight size={16} />
            </button>
            : <textarea aria-label="Message Arca" placeholder={configuredInput ? "Optional message…" : mode === "Request" ? "Enter a prompt…" : "Write a message…"} ref={composer} value={draft}
              onChange={(event) => setDraft(event.target.value)} onKeyDown={sendWithKeyboard} rows={1} />}
          <div className="composer-actions">
            <button type="button" className="button quiet composer-preview" aria-label="Preview request" title="Preview request"
              onClick={(event) => requestPreview(event.currentTarget)}><SquareCode size={18} /><span>Preview request</span></button>
            {running
              ? <button type="button" aria-label="Stop response" title="Stop response" className="send" onClick={() => controller.current?.abort()}>
                <Square size={16} fill="currentColor" /><span>Stop</span>
              </button>
              : <button type="submit" aria-label="Send message" title="Send message" className="send" disabled={!canSend(draft)}>
                <ArrowUp size={20} /><span>Send</span>
              </button>}
          </div>
        </div>
      </form>
      {noticeContent && !sidebar && <div className="notice" role="status">{noticeContent}</div>}
    </main>

    {sidebar && <aside id="request-sidebar" className="panel settings-panel" aria-labelledby="request-sidebar-title">
      <header className="panel-header">
        <div className="sidebar-heading">
          {sidebar.kind !== "settings" && <button type="button" className="icon-button subtle-button sidebar-back"
            aria-label="Back to request settings" title="Back to request settings" onClick={backToSettings}><ArrowLeft size={19} /></button>}
          <h2 id="request-sidebar-title" ref={sidebarHeading} tabIndex={-1}>
            {sidebar.kind === "preview" && sidebar.last ? "Last Request" : sidebarTitles[sidebar.kind]}
          </h2>
        </div>
        <button type="button" className="icon-button subtle-button" aria-label="Close sidebar" title="Close sidebar"
          onClick={closeSidebar}><X size={18} /></button>
      </header>
      {noticeContent && <div className="sidebar-notice" role="status">{noticeContent}</div>}
      <div className="sidebar-page" hidden={sidebar.kind !== "settings"}>
        <RequestSettings settings={settings} apiKey={apiKey} vaultScope={vaultScope} headers={customHeaders}
          presets={presets} update={update}
          updateKey={(key) => updateSecret({ key })} updateHeaders={(headers) => updateSecret({ headers })}
          browseProviders={(trigger) => showSidebar({ kind: "providers" }, trigger)}
          browseModels={(trigger) => showSidebar({ kind: "models" }, trigger)} preview={requestPreview}
          lastRequest={lastPlan ? (trigger) => showSidebar({ kind: "preview", preview: lastPlan, last: true, sample: false }, trigger) : undefined}
          mode={mode} updateParameter={updateParameter} focus={sidebar.kind === "settings" ? sidebar.focus : undefined}
          rawBody={rawBody} toggleRaw={(enabled) => updateRawDraft({ enabled })} updateRaw={(body) => updateRawDraft({ body })}
          onInputFocused={backToSettings}
          savePreset={savePreset} loadPreset={(id) => {
            const preset = presets.find((item) => item.id === id);
            if (preset) {
              const target = { ...defaults, ...preset.settings };
              setSettings((current) => {
                const scope = parameterScope(target);
                const previous = current.parameters[scope] ?? {};
                const tabHeaders = Object.fromEntries(parameterCatalog[target.protocol]
                  .filter((field) => field.target === "header" && field.tabOnly && previous[field.path] !== undefined)
                  .map((field) => [field.path, previous[field.path]]));
                return {
                  ...target, parameters: {
                    ...current.parameters, [scope]: { ...configuredParameters(target), ...tabHeaders },
                  },
                };
              });
              setNotice("Preset applied.");
            }
          }} />
      </div>
      {sidebar.kind !== "settings" && <div className="sidebar-page" key={sidebar.kind}>
        {sidebar.kind === "models" && <ModelBrowser settings={settings} apiKey={apiKey} headers={customHeaders}
          choose={(model) => { update({ model }); backToSettings(); }}
          manual={() => setSidebar({ kind: "settings", focus: "model" })} />}
        {sidebar.kind === "providers" && <ProviderBrowser current={settings.provider} pinned={pinned}
          togglePin={(id) => setPinned((items) => items.includes(id) ? items.filter((value) => value !== id) : [...items, id])}
          choose={(id) => {
            setSettings((current) => id === current.provider ? current : selectProvider(current, providerOf(id)));
            backToSettings();
          }} />}
        {sidebar.kind === "response" && <ProviderResponse data={sidebar.data} />}
        {sidebar.kind === "preview" && <RequestPreview plan={sidebar.preview} sample={sidebar.sample} wrap={wrap} toggleWrap={setWrap} />}
      </div>}
    </aside>}
    {overlay && <button type="button" className="drawer-scrim" aria-label={sidebarOpen ? "Close request sidebar" : "Close history panel"} tabIndex={-1}
      onClick={sidebarOpen ? closeSidebar : closeHistory} />}
  </div>;
}
