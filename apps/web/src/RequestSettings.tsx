import { ArrowRight, Bookmark, BookmarkPlus, Boxes, ChevronRight, History, List, SquareCode } from "lucide-react";
import { cloneElement, isValidElement, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ParameterFields } from "./ParameterFields";
import { ProviderKey } from "./ProviderKey";
import { parameterCatalog } from "./parameterCatalog";
import { configuredParameters } from "./parameters";
import {
  endpointHelp, modelListPath, protocols, providerOf, requestPath,
  type Mode, type Preset, type Protocol, type Settings,
} from "./settings";

export type SettingsFocus = "structured" | "raw" | "model" | "endpoint" | "key";

type Props = {
  settings: Settings;
  apiKey: string;
  vaultScope?: string;
  headers: string;
  presets: Preset[];
  update(patch: Partial<Settings>): void;
  updateKey(value: string): void;
  updateHeaders(value: string): void;
  browseProviders(trigger: HTMLButtonElement): void;
  browseModels(trigger: HTMLButtonElement): void;
  preview(trigger: HTMLButtonElement): void;
  lastRequest?: (trigger: HTMLButtonElement) => void;
  mode: Mode;
  focus?: SettingsFocus;
  rawBody?: string;
  toggleRaw(enabled: boolean): void;
  updateRaw(body: string): void;
  onInputFocused(): void;
  updateParameter(path: string, value: string | null | undefined): void;
  savePreset(name: string): boolean;
  loadPreset(id: string): void;
};

export function Label({ name, hint, children }: { name: string; hint?: string; children: ReactNode }) {
  const id = useId();
  const field = isValidElement<{ "aria-labelledby"?: string; "aria-describedby"?: string }>(children) &&
    typeof children.type === "string" && ["input", "select", "textarea"].includes(children.type)
    ? cloneElement(children, { "aria-labelledby": id, "aria-describedby": hint ? id + "-hint" : undefined })
    : children;
  return <label className="field"><span id={id}>{name}</span>{field}{hint && <small id={id + "-hint"}>{hint}</small>}</label>;
}

function NumberField({ name, value, update, min, max, step = "any", placeholder }: {
  name: string; value: string; update(value: string): void; min?: number; max?: number; step?: number | "any"; placeholder?: string;
}) {
  return <Label name={name}><input type="number" value={value} onChange={(event) => update(event.target.value)}
    min={min} max={max} step={step} placeholder={placeholder ?? "Provider default"} /></Label>;
}

function Toggle({ name, checked, onChange }: { name: string; checked: boolean; onChange(value: boolean): void }) {
  return <label className="toggle-row">
    <span>{name}</span><input className="switch" type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
  </label>;
}

export function ProviderMark({ id, size = 23 }: { id: string; size?: number }) {
  const provider = providerOf(id);
  return <span className="provider-mark" aria-hidden style={{ width: size, height: size }}>
    {provider.image ? <img src={provider.image} width={size} height={size} alt="" loading="lazy" decoding="async" /> : <Boxes size={size - 7} />}
  </span>;
}

const tabs = ["Connection", "Generation", "Parameters", "HTTP", "Presets"] as const;
type SettingsTab = typeof tabs[number];

export function RequestSettings(props: Props) {
  const { settings: s, update } = props;
  const provider = providerOf(s.provider);
  const chatCompletions = s.protocol === "openai-completions";
  const responses = s.protocol === "openai-responses";
  const anthropic = s.protocol === "anthropic-messages";
  const gemini = s.protocol === "gemini-generate-content";
  const interactions = s.protocol === "gemini-interactions";
  const bedrock = s.protocol === "aws-bedrock-converse";
  const rawEnabled = props.rawBody !== undefined;
  const fields = parameterCatalog[s.protocol].filter((field) =>
    rawEnabled ? field.target === "header" : field.target !== "model" && field.target !== "streaming");
  const values = configuredParameters(s);
  const setCount = fields.filter((field) => values[field.path] !== undefined && (!field.requestOnly || props.mode === "Request")).length;
  const rawEditor = useRef<HTMLTextAreaElement>(null);
  const modelEditor = useRef<HTMLInputElement>(null);
  const endpointEditor = useRef<HTMLInputElement>(null);
  const keyEditor = useRef<HTMLInputElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const navId = useId();
  const [tab, setTab] = useState<SettingsTab>("Connection");
  const { focus, onInputFocused } = props;
  const selected = focus === "raw" ? "Generation" : focus === "structured" ? "Parameters" : focus ? "Connection" : tab;
  useLayoutEffect(() => {
    setTab(selected);
    scroll.current?.scrollTo(0, 0);
  }, [selected]);
  useEffect(() => {
    if (!focus || focus === "structured") return;
    const editor = { raw: rawEditor, model: modelEditor, endpoint: endpointEditor, key: keyEditor }[focus].current;
    editor?.scrollIntoView({ block: "nearest" });
    editor?.focus({ preventScroll: true });
    onInputFocused();
  }, [focus, onInputFocused]);
  const effortOptions = gemini || interactions ? ["minimal", "low", "medium", "high", "xhigh"] : anthropic || bedrock
    ? ["low", "medium", "high", "xhigh", "max"] : ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
  const numberField = (name: string, key: "temperature" | "topP" | "topK" | "maxTokens" | "frequency" | "presence" | "seed" | "thinkingBudget" | "timeout",
    min?: number, max?: number, step?: number, placeholder?: string) =>
    <NumberField name={name} value={s[key]} update={(value) => update({ [key]: value })} min={min} max={max} step={step} placeholder={placeholder} />;

  function changeProtocol(protocol: Protocol) {
    update({
      protocol, path: requestPath(provider, protocol), modelListPath: modelListPath(s.base, protocol, provider.id),
      effort: "", thinkingBudget: "", summary: false,
      format: (protocol === "anthropic-messages" || protocol === "aws-bedrock-converse") && s.format === "json" ? "default" : s.format,
    });
  }

  function tabKeyboard(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const next = event.key === "ArrowRight" ? (index + 1) % tabs.length :
      event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length :
      event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : undefined;
    if (next === undefined) return;
    event.preventDefault();
    setTab(tabs[next]);
    event.currentTarget.parentElement?.querySelectorAll("button")[next]?.focus();
  }

  const pane = (name: SettingsTab) => ({
    className: "settings-tab-content", role: "tabpanel",
    id: navId + "-panel-" + name, "aria-labelledby": navId + "-tab-" + name, hidden: selected !== name,
  });

  return <>
    <div className="settings-tabs" role="tablist" aria-label="Request configuration">
      {tabs.map((name, index) => <button type="button" role="tab" key={name} id={navId + "-tab-" + name}
        aria-selected={selected === name} aria-controls={navId + "-panel-" + name} tabIndex={selected === name ? 0 : -1}
        title={name === "Parameters" && setCount > 0 ? setCount + " set" : undefined}
        onClick={() => setTab(name)} onKeyDown={(event) => tabKeyboard(event, index)}>
        {name}{name === "Parameters" && setCount > 0 && <span className="settings-tab-count" aria-hidden="true">{setCount}</span>}
      </button>)}
    </div>
    <div className="panel-scroll settings-scroll" ref={scroll}>
      <div {...pane("Connection")}>
        <section className="settings-section">
          <h3>Provider &amp; model</h3>
          <div className="settings-card fields">
            <div className="field">
              <span>Provider</span>
              <button type="button" className="provider-control" aria-label="Choose provider"
                onClick={(event) => props.browseProviders(event.currentTarget)}>
                <ProviderMark id={s.provider} size={30} /><strong>{provider.name}</strong><ChevronRight size={17} />
              </button>
            </div>
            <Label name="Protocol"><select value={s.protocol} onChange={(event) => changeProtocol(event.target.value as Protocol)}>
              {Object.entries(protocols).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
            </select></Label>
            <Label name="Model ID" hint={rawEnabled ? "Used for a model placeholder in the request path." : undefined}>
              <input className="mono" ref={modelEditor} value={s.model} onChange={(event) => update({ model: event.target.value })}
                placeholder="Enter model ID" autoComplete="off" spellCheck={false} />
            </Label>
            <button type="button" className="button outlined full browse-models" onClick={(event) => props.browseModels(event.currentTarget)}>
              <List size={17} /> Browse models <ChevronRight size={16} />
            </button>
          </div>
        </section>
        <section className="settings-section">
          <h3>Endpoint &amp; access</h3>
          <div className="settings-card fields">
            <Label name="Base URL" hint={endpointHelp[provider.id]}><input ref={endpointEditor} className="mono" value={s.base}
              placeholder={provider.basePlaceholder ?? "https://api.example.com/v1"} autoComplete="off"
              onChange={(event) => update({ base: event.target.value })} /></Label>
            <div className="field-pair">
              <Label name="Authentication"><select value={s.auth} onChange={(event) => update({ auth: event.target.value as Settings["auth"] })}>
                <option value="api-key">API key</option><option value="none">None</option>
              </select></Label>
              <Label name="Connection route"><select value={s.transport} onChange={(event) => update({ transport: event.target.value as Settings["transport"] })}>
                <option value="auto">Automatic</option><option value="browser">Direct browser</option>
              </select></Label>
            </div>
            {s.auth === "api-key" && <ProviderKey key={props.vaultScope ?? s.provider}
              inputRef={keyEditor} scope={props.vaultScope} value={props.apiKey} change={props.updateKey} />}
          </div>
        </section>
      </div>
      <div {...pane("Generation")}>
        {props.mode === "Request" && <section className="settings-section">
          <h3>Request body</h3>
          <div className="settings-card fields">
            <Label name="Body format"><select value={rawEnabled ? "raw" : "parameters"}
              onChange={(event) => props.toggleRaw(event.target.value === "raw")}>
              <option value="parameters">From parameters</option><option value="raw">Raw JSON</option>
            </select></Label>
            {rawEnabled && <Label name="Raw JSON body" hint="Sent exactly as entered. This draft stays in the tab.">
              <textarea ref={rawEditor} className="mono" rows={8} value={props.rawBody} placeholder="Paste the complete JSON body"
                spellCheck={false} autoComplete="off" autoCapitalize="off" onChange={(event) => props.updateRaw(event.target.value)} />
            </Label>}
          </div>
        </section>}
        {!rawEnabled && <section className="settings-section">
          <h3>Instructions</h3>
          <div className="settings-card fields">
            <Label name="System instructions"><textarea value={s.system} rows={3} placeholder="Optional"
              onChange={(event) => update({ system: event.target.value })} /></Label>
          </div>
        </section>}
        <section className="settings-section">
          <h3>Execution</h3>
          <div className="settings-card fields">
            {(!rawEnabled || gemini || bedrock) && <Toggle name={rawEnabled ? "Streaming endpoint" : "Streaming"}
              checked={s.streaming} onChange={(streaming) => update({ streaming })} />}
            {!rawEnabled && interactions && props.mode === "Chat" && <p className="field-note">
              Chat stores interactions with the provider by default to continue the thread. Set store to false in Parameters to send local text history.
            </p>}
            {numberField("Timeout (seconds)", "timeout", 1, 300, 1, "90")}
          </div>
        </section>
        {!rawEnabled && <><section className="settings-section">
          <h3>Sampling defaults</h3>
          <div className="settings-card fields">
            {!interactions && <div className="field-pair">
              {numberField("Temperature", "temperature", 0, anthropic || bedrock ? 1 : 2)}
              {numberField("Top P", "topP", 0, 1)}
            </div>}
            <div className="field-pair">
              {numberField("Max output tokens", "maxTokens", anthropic ? 0 : 1, 2_000_000, 1)}
              {(anthropic || gemini) && numberField("Top K", "topK", 1, 200, 1)}
              {(chatCompletions || gemini || interactions) && numberField("Seed", "seed", -2147483648, 2147483647, 1)}
            </div>
            {chatCompletions && <div className="field-pair">
              {numberField("Frequency penalty", "frequency", -2, 2)}
              {numberField("Presence penalty", "presence", -2, 2)}
            </div>}
            {!responses && <Label name="Stop sequences" hint="Enter one sequence per line.">
              <textarea className="mono" value={s.stop} rows={2} onChange={(event) => update({ stop: event.target.value })} />
            </Label>}
          </div>
        </section>
        <section className="settings-section">
          <h3>Reasoning defaults</h3>
          <div className="settings-card fields">
            <Label name={gemini || interactions ? "Thinking level" : "Reasoning effort"}>
              <select value={s.effort} onChange={(event) => update({ effort: event.target.value })}>
                <option value="">Provider default</option>
                {effortOptions.map((value) => <option key={value} value={value}>{value}</option>)}
              </select>
            </Label>
            {(anthropic || (gemini && !s.effort)) && numberField("Thinking budget", "thinkingBudget", anthropic ? 1024 : -1, anthropic ? 128000 : 32768, 1)}
            {(responses || gemini || interactions) && <Toggle name={gemini ? "Include thoughts" : "Request reasoning summary"}
              checked={s.summary} onChange={(summary) => update({ summary })} />}
          </div>
        </section>
        <section className="settings-section">
          <h3>Response format defaults</h3>
          <div className="settings-card fields">
            <Label name="Output"><select value={s.format} onChange={(event) => update({ format: event.target.value as Settings["format"] })}>
              <option value="default">Provider default</option>
              {!anthropic && !bedrock && <option value="json">JSON object</option>}
              <option value="schema">JSON schema</option>
            </select></Label>
            {s.format === "schema" && <>
              {(responses || chatCompletions || bedrock) && <>
                <Label name="Schema name"><input className="mono" value={s.schemaName} onChange={(event) => update({ schemaName: event.target.value })} /></Label>
                {!bedrock && <Toggle name="Strict schema" checked={s.strict} onChange={(strict) => update({ strict })} />}
              </>}
              <Label name="JSON schema"><textarea className="mono" rows={5} value={s.schema} spellCheck={false}
                placeholder={'{"type":"object","properties":{},"additionalProperties":false}'}
                onChange={(event) => update({ schema: event.target.value })} /></Label>
            </>}
          </div>
        </section></>}
      </div>
      <div {...pane("Parameters")}>
        <ParameterFields key={s.protocol + (rawEnabled ? "-headers" : "")} protocol={s.protocol} fields={fields} values={values}
          setCount={setCount} mode={props.mode} update={props.updateParameter}
          headersOnly={rawEnabled} focusInput={selected === "Parameters" && focus === "structured"} onInputFocused={onInputFocused} />
      </div>
      <div {...pane("HTTP")}>
        <section className="settings-section">
          <h3>{rawEnabled ? "Advanced HTTP" : "Advanced HTTP & JSON"}</h3>
          <div className="settings-card fields">
            <Label name="Request path"><input className="mono" value={s.path} onChange={(event) => update({ path: event.target.value })}
              placeholder="/chat/completions" spellCheck={false} /></Label>
            <Label name="Model list path"><input className="mono" value={s.modelListPath} onChange={(event) => update({ modelListPath: event.target.value })}
              placeholder="/models" spellCheck={false} /></Label>
            <Label name="Custom headers" hint="JSON object with string values. Kept in this tab."><textarea className="mono" rows={3}
              value={props.headers} placeholder={'{"OpenAI-Project":"proj_…"}'} spellCheck={false}
              onChange={(event) => props.updateHeaders(event.target.value)} /></Label>
            {!rawEnabled && <Label name="Extra JSON" hint="Add provider-specific fields or override generation parameters."><textarea className="mono"
              rows={5} value={s.extra} placeholder={'{"metadata":{"purpose":"evaluation"}}'} spellCheck={false}
              onChange={(event) => update({ extra: event.target.value })} /></Label>}
          </div>
        </section>
      </div>
      <div {...pane("Presets")}>
        <section className="settings-section">
          <h3>Save current configuration</h3>
          <div className="settings-card fields">
            <form className="preset-form" onSubmit={(event) => {
              event.preventDefault();
              const form = event.currentTarget;
              const name = String(new FormData(form).get("preset") ?? "").trim();
              if (name && props.savePreset(name)) form.reset();
            }}>
              <input name="preset" aria-label="Preset name" placeholder="Preset name" required maxLength={64} />
              <button type="submit" className="button outlined" aria-label="Save preset"><BookmarkPlus size={17} /> Save</button>
            </form>
            <p className="field-note">Presets keep request settings and parameters. Keys, custom headers and raw drafts stay in this tab.</p>
          </div>
        </section>
        <section className="settings-section">
          <h3>Saved presets</h3>
          {props.presets.length ? <div className="preset-list">{props.presets.map((preset) =>
            <button key={preset.id} className="preset-row" type="button" onClick={() => props.loadPreset(preset.id)}>
              <Bookmark size={17} /><span><strong>{preset.name}</strong>
                <small>{providerOf(preset.settings.provider).name}{preset.settings.model && " · " + preset.settings.model}</small></span>
              <ArrowRight size={16} />
            </button>)}</div> : <p className="panel-empty">Save a configuration to reuse it here.</p>}
        </section>
      </div>
    </div>
    <footer className="panel-footer request-footer">
      {props.lastRequest && <button type="button" className="button quiet" onClick={(event) => props.lastRequest?.(event.currentTarget)}>
        <History size={16} /> Last request
      </button>}
      <button type="button" className="button primary full" onClick={(event) => props.preview(event.currentTarget)}>
        <SquareCode size={18} /> Preview request
      </button>
    </footer>
  </>;
}
