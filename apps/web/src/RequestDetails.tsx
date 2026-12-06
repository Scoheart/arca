import { AlertCircle, ArrowRight, Check, Copy, KeyRound, List, Pin, PinOff, RefreshCw, Search, WrapText, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { loadModels, type Preview, type ResponseData } from "./api";
import { ProviderMark } from "./RequestSettings";
import { providerOf, providers, type Provider, type Settings } from "./settings";

export function CopyButton({ value, name, className = "icon-button subtle-button" }: {
  value: string; name: string; className?: string;
}) {
  const [feedback, setFeedback] = useState<"copied" | "failed">();
  useEffect(() => {
    if (!feedback) return;
    const id = window.setTimeout(() => setFeedback(undefined), 1800);
    return () => window.clearTimeout(id);
  }, [feedback]);
  const label = feedback === "copied" ? "Copied" : feedback === "failed" ? "Copy failed" : name;
  return <button type="button" className={className} aria-label={label} title={label} data-feedback={feedback}
    onClick={async () => {
      try { await navigator.clipboard.writeText(value); setFeedback("copied"); }
      catch { setFeedback("failed"); }
    }}>{feedback === "copied" ? <Check size={16} /> : feedback === "failed" ? <AlertCircle size={16} /> : <Copy size={16} />}
    {className.includes("button labeled") && <span>{label}</span>}
  </button>;
}

function CodeViewer({ content, name, title, copyName, wrap, onWrap, json }: {
  content: string; name: string; title: string; copyName: string; wrap: boolean; onWrap(value: boolean): void; json: boolean;
}) {
  const highlighted = useMemo(() => {
    if (!json || content.length > 36_000) return content;
    const tokens = /("(?:[^"\\]|\\.)*")(\s*(?=:))?|(-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\btrue\b|\bfalse\b|\bnull\b)/g;
    const parts = [];
    let cursor = 0;
    for (const token of content.matchAll(tokens)) {
      const start = token.index;
      parts.push(content.slice(cursor, start), <span key={start} className={token[2] !== undefined
        ? "json-key" : token[1] ? "json-string" : "json-value"}>{token[0]}</span>);
      cursor = start + token[0].length;
    }
    return [...parts, content.slice(cursor)];
  }, [content, json]);

  return <section className="code-viewer">
    <header className="preview-body-header">
      <h3>{title}</h3>
      <div className="preview-actions">
        <button className="button quiet wrap-toggle" type="button" aria-pressed={wrap}
          onClick={() => onWrap(!wrap)}><WrapText size={16} /><span>Wrap</span></button>
        <CopyButton value={content} name={copyName} className="button labeled quiet" />
      </div>
    </header>
    <pre className="json-body" data-wrap={wrap} tabIndex={0} aria-label={name}><code>{highlighted}</code></pre>
  </section>;
}

export function RequestPreview({ plan, sample, wrap, toggleWrap }: {
  plan: Preview; sample: boolean; wrap: boolean; toggleWrap(value: boolean): void;
}) {
  return <div className="preview-content">
    <section className="http-card" aria-label="Request destination">
      <div className="http-reference"><span className="method">{plan.method}</span><code>{plan.url}</code></div>
      <p className="preview-note">{plan.relay ? "Vercel relay · Encrypted request credentials" : "Direct browser request"}</p>
    </section>
    {sample && <p className="preview-note">Showing a sample prompt until you enter a message.</p>}
    {plan.verbatim && <p className="preview-note">The preview formats JSON and masks credentials. Arca sends the raw editor text.</p>}
    <section className="inspector-section">
      <h3>Headers</h3>
      <dl className="headers">{Object.entries(plan.headers).map(([name, value]) =>
        <div key={name}><dt>{name}</dt><dd data-redacted={value === "[Redacted]"}>{value === "[Redacted]" && <KeyRound size={12} />}{value}</dd></div>)}</dl>
    </section>
    <CodeViewer title="Request JSON" name="Request JSON" content={plan.body} copyName="Copy JSON" json wrap={wrap} onWrap={toggleWrap} />
  </div>;
}

export function ProviderResponse({ data }: { data: ResponseData }) {
  const [wrap, setWrap] = useState(false);
  return <div className="preview-content">
    {data.truncated && <p className="preview-note">Showing the first 512 Ki characters of the response.</p>}
    <CodeViewer title={data.format === "JSON" ? "Response JSON" : data.format === "SSE" ? "Stream events (SSE)" : "Stream events (AWS EventStream)"}
      name="Provider response data" content={data.content} copyName="Copy response data" json={data.format === "JSON"} wrap={wrap} onWrap={setWrap} />
  </div>;
}

function SidebarSearch({ query, change, subject }: {
  query: string; change(value: string): void; subject: string;
}) {
  const label = "Search " + subject;
  return <div className="search"><Search size={17} />
    <input type="search" aria-label={label} placeholder={label} value={query} onChange={(event) => change(event.target.value)} />
    {query && <button type="button" className="icon-button subtle-button" aria-label={"Clear " + subject + " search"}
      onClick={() => change("")}><X size={16} /></button>}
  </div>;
}

const collator = new Intl.Collator("en", { sensitivity: "base", numeric: true });
const providerList = providers.slice(1).sort((a, b) => collator.compare(a.name, b.name));

export function ProviderBrowser({ current, pinned, choose, togglePin }: {
  current: string; pinned: string[]; choose(id: string): void; togglePin(id: string): void;
}) {
  const [query, setQuery] = useState("");
  const needle = query.trim().toLowerCase();
  const custom = providerOf("custom");
  const matches = ({ name, id, aliases = [] }: Provider) =>
    [name, id, ...aliases].some((value) => value.toLowerCase().includes(needle));
  const matching = providerList.filter(matches);
  const favorites = matching.filter((item) => pinned.includes(item.id));
  const regular = matching.filter((item) => !pinned.includes(item.id));

  function row(provider: Provider) {
    const isPinned = pinned.includes(provider.id);
    return <div className="provider-row" key={provider.id} data-selected={current === provider.id}>
      <button className="picker-option" type="button" aria-pressed={current === provider.id} onClick={() => choose(provider.id)}>
        <ProviderMark id={provider.id} size={29} />
        <span>{provider.name}</span>
        {current === provider.id && <Check size={17} />}
      </button>
      {provider.id !== "custom" && <button type="button" className="icon-button subtle-button pin-button"
        aria-label={(isPinned ? "Unpin " : "Pin ") + provider.name} title={isPinned ? "Unpin provider" : "Pin provider"}
        onClick={() => togglePin(provider.id)}>{isPinned ? <PinOff size={16} /> : <Pin size={16} />}</button>}
    </div>;
  }

  return <>
    <div className="model-tools"><SidebarSearch query={query} change={setQuery} subject="providers" /></div>
    <div className="model-results">
      {matches(custom) && row(custom)}
      {favorites.length > 0 && <section className="picker-group"><h3>Pinned</h3>{favorites.map(row)}</section>}
      {regular.length > 0 && <section className="picker-group"><h3>{favorites.length ? "Other providers" : "Providers"}</h3>{regular.map(row)}</section>}
      {!matches(custom) && matching.length === 0 && <p className="panel-empty">No matching providers.</p>}
    </div>
  </>;
}

export function ModelBrowser({ settings, apiKey, headers, choose, manual }: {
  settings: Settings; apiKey: string; headers: string; choose(id: string): void; manual(): void;
}) {
  const [query, setQuery] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [models, setModels] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [bundled, setBundled] = useState(false);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    setModels([]);
    setBundled(false);
    async function list() {
      const provider = providerOf(settings.provider);
      const fallback = async () => {
        const { default: directory } = await import("../../../packages/data/provider-models.json");
        const entry = (directory as Record<string, { seed?: { id: string }[]; catalog?: { id: string }[] }>)[provider.id];
        const ids = (entry?.seed ?? entry?.catalog)?.map(({ id }) => id) ?? [];
        if (!controller.signal.aborted && ids.length) setBundled(true);
        return ids;
      };
      if (provider.discovery === "static") return fallback();
      try {
        return await loadModels(settings, apiKey, headers, controller.signal);
      } catch (error) {
        if (controller.signal.aborted || provider.id === "custom") throw error;
        const ids = await fallback();
        if (!ids.length) throw error;
        return ids;
      }
    }
    list().then((ids) => {
      if (!controller.signal.aborted) setModels(ids);
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message.split(apiKey || "\u0000").join("[Redacted]"));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [settings, apiKey, headers, attempt]);

  const matching = models.filter((model) => model.toLowerCase().includes(query.trim().toLowerCase()));
  return <>
    <div className="model-tools">
      <SidebarSearch query={query} change={setQuery} subject="models" />
      <button type="button" className="icon-button subtle-button" title="Refresh models" aria-label="Refresh models"
        disabled={loading} onClick={() => setAttempt((value) => value + 1)}><RefreshCw size={17} /></button>
    </div>
    <div className="model-results" aria-busy={loading}>
      {!loading && bundled && <p className="panel-empty" role="status">Bundled model catalog</p>}
      {loading ? <p className="panel-empty" role="status">Fetching models…</p> : error ? <div className="picker-error" role="alert">
        <AlertCircle size={19} /><div><strong>Could not load models</strong><p>{error}</p></div>
      </div> :
        matching.length ? matching.slice(0, 160).map((model) =>
          <button key={model} type="button" className="model-row" aria-pressed={settings.model === model} onClick={() => choose(model)}>
            <List size={14} /><code>{model}</code>{settings.model === model && <Check size={16} />}
          </button>) : <p className="panel-empty">{query ? "No matching models." : "The provider returned no models."}</p>}
      {!loading && matching.length > 160 && <p className="panel-empty">Showing 160 of {matching.length} models. Search to narrow the list.</p>}
    </div>
    <footer className="panel-footer"><button className="button outlined full" type="button" onClick={manual}>Enter model ID <ArrowRight size={16} /></button></footer>
  </>;
}
