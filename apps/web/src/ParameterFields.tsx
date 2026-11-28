import { ArrowUpRight, ChevronDown, Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type Ref } from "react";
import { parameterGroups, parameterReference, type Parameter } from "./parameterCatalog";
import { parameterError, type ParameterValues } from "./parameters";
import type { Mode, Protocol } from "./settings";

function ParameterEditor({ field, value, disabled, onChange, containerRef }: {
  field: Parameter;
  value: string | null | undefined;
  disabled: boolean;
  onChange(value: string | null | undefined): void;
  containerRef?: Ref<HTMLDivElement>;
}) {
  const id = useId();
  const invalid = parameterError(field, value);
  const error = disabled ? "" : invalid;
  const scalar = value ?? "";
  const example = field.kind === "json" ? JSON.stringify(field.example, null, 2) : undefined;
  const attrs = {
    id, disabled, "aria-invalid": !!error,
    "aria-labelledby": id + "-label",
    "aria-describedby": id + "-help" + (error ? " " + id + "-error" : ""),
  };
  const setOptional = (raw: string) => onChange(raw === "" ? undefined : raw);
  let editor;

  if (value === null) {
    editor = <p className="parameter-null"><code>null</code> will be sent</p>;
  } else if (field.kind === "boolean" || field.kind === "choice") {
    const choices = field.kind === "boolean" ? ["true", "false"] : field.choices;
    editor = <select {...attrs} value={scalar} onChange={(event) => setOptional(event.target.value)}>
      <option value="">Use default</option>
      {choices.map((choice) => <option key={choice} value={choice}>{choice}</option>)}
    </select>;
  } else if (field.kind === "json") {
    editor = <textarea {...attrs} className="mono" rows={3} value={scalar} spellCheck={false} autoComplete="off"
      placeholder={example} onChange={(event) => setOptional(event.target.value)} />;
  } else if (field.kind === "multi") {
    const parsed: unknown = !invalid && value !== undefined ? JSON.parse(value) : undefined;
    const selected = Array.isArray(parsed) ? parsed : [];
    editor = <fieldset {...attrs} className="parameter-multi">
      {field.choices.map((choice) => <label key={choice}>
        <input type="checkbox" checked={selected.includes(choice)} onChange={(event) => {
          const next = event.target.checked ? [...selected, choice] : selected.filter((item) => item !== choice);
          onChange(JSON.stringify(next));
        }} />
        <code>{choice}</code>
      </label>)}
    </fieldset>;
  } else {
    const numeric = field.kind === "number" || field.kind === "integer";
    editor = <input {...attrs} className="mono" type={numeric ? "number" : "text"} value={scalar}
      min={numeric ? field.min : undefined} max={numeric ? field.max : undefined}
      step={field.kind === "integer" ? 1 : numeric ? "any" : undefined}
      placeholder={field.kind === "string" ? field.placeholder ?? "Use default" : "Use default"}
      autoComplete="off" spellCheck={false}
      onChange={(event) => field.kind === "string" && field.target !== "header"
        ? onChange(event.target.value) : setOptional(event.target.value)} />;
  }

  return <div className="parameter-field" data-field={field.path} data-set={value !== undefined} data-disabled={disabled} ref={containerRef}>
    <div className="parameter-field-title">
      <label id={id + "-label"} htmlFor={id}><code>{field.path}</code></label>
      {disabled ? <span>Request only</span> : <div className="parameter-actions">
        {example !== undefined && value === undefined && <button type="button" onClick={() => onChange(example)}>Use example</button>}
        {field.nullable && value !== null && <button type="button" onClick={() => onChange(null)}>Set null</button>}
        {value !== undefined && <button type="button" aria-label={"Clear " + field.path} onClick={() => onChange(undefined)}>Reset</button>}
      </div>}
    </div>
    <p id={id + "-help"} className="parameter-help">{field.help}{field.tabOnly && !disabled ? " This tab only." : ""}</p>
    {editor}
    {error && <p id={id + "-error"} className="error-text">{error}</p>}
  </div>;
}

export function ParameterFields({ protocol, fields, values, setCount, mode, headersOnly, focusInput, onInputFocused, update }: {
  protocol: Protocol;
  fields: Parameter[];
  values: ParameterValues;
  setCount: number;
  mode: Mode;
  headersOnly: boolean;
  focusInput: boolean;
  onInputFocused(): void;
  update(path: string, value: string | null | undefined): void;
}) {
  const [query, setQuery] = useState("");
  const [onlySet, setOnlySet] = useState(false);
  const [opened, setOpened] = useState<Parameter["group"][]>([]);
  const groupId = useId();
  const structuredInput = useRef<HTMLDivElement>(null);
  const active = (field: Parameter) => !field.requestOnly || mode === "Request";
  const isSet = (field: Parameter) => active(field) && values[field.path] !== undefined;
  const queryTerms = query.toLowerCase().trim().split(/[\s._-]+/).filter(Boolean);
  const searching = onlySet || queryTerms.length > 0;
  const visible = fields.filter((field) => {
    const haystack = (field.path + " " + field.help + " " + field.group).toLowerCase();
    return (!onlySet || isSet(field)) && queryTerms.every((term) => haystack.includes(term));
  });

  useEffect(() => {
    if (!focusInput) return;
    if (query || onlySet) {
      setQuery("");
      setOnlySet(false);
      return;
    }
    if (!opened.includes("Input")) {
      setOpened([...opened, "Input"]);
      return;
    }
    const editor = structuredInput.current;
    editor?.scrollIntoView({ block: "start" });
    editor?.querySelector("textarea")?.focus({ preventScroll: true });
    onInputFocused();
  }, [focusInput, query, onlySet, opened, onInputFocused]);

  return <div className="parameter-fields">
    <div className="parameter-toolbar">
      <div className="parameter-search">
        <div className="search"><Search size={17} />
          <input type="search" aria-label="Search parameters" placeholder="Search parameters" value={query}
            onChange={(event) => setQuery(event.target.value)} />
          {query && <button type="button" className="icon-button subtle-button" aria-label="Clear parameter search" onClick={() => setQuery("")}><X size={16} /></button>}
        </div>
        <button type="button" aria-pressed={onlySet} className="button outlined parameter-filter" onClick={() => setOnlySet(!onlySet)}>
          Set only <span>{setCount}</span>
        </button>
      </div>
      <div className="parameter-reference">
        <span>{searching ? visible.length + " of " : ""}{fields.length} fields</span>
        <a href={parameterReference[protocol]} target="_blank" rel="noreferrer">API reference <ArrowUpRight size={13} /></a>
        {protocol === "anthropic-messages" &&
          <a href="https://platform.claude.com/docs/en/api/beta/messages/create" target="_blank" rel="noreferrer">Beta reference <ArrowUpRight size={13} /></a>}
      </div>
    </div>
    {fields.length > 0 && <p className="parameter-intro">{headersOnly
      ? "Raw JSON supplies the request body. Edit supported HTTP headers here."
      : "Set fields to override generation defaults and Extra JSON."}</p>}
    {visible.length ? parameterGroups.map((group) => {
      const groupFields = visible.filter((field) => field.group === group);
      if (!groupFields.length) return null;
      const id = groupId + "-" + group;
      const expanded = searching || opened.includes(group);
      const configured = groupFields.filter(isSet).length;
      const groupLabel = <><span>{group}</span>
        <small>{configured ? configured + " set · " : ""}{groupFields.length}</small></>;
      return <section className="parameter-section" key={group}>
        <h3>
          {searching ? <span className="parameter-group">{groupLabel}</span>
            : <button className="parameter-group" type="button" aria-expanded={expanded} aria-controls={id}
              onClick={() => setOpened((groups) => expanded ? groups.filter((item) => item !== group) : [...groups, group])}>
              {groupLabel}<ChevronDown size={16} />
            </button>}
        </h3>
        <div id={id} className="parameter-editors" hidden={!expanded}>
          {expanded && groupFields.map((field) => <ParameterEditor key={field.path} field={field} disabled={!active(field)}
            containerRef={field.structuredInput ? structuredInput : undefined}
            value={values[field.path]} onChange={(value) => update(field.path, value)} />)}
        </div>
      </section>;
    }) : <p className="panel-empty parameter-empty">{fields.length ? "No matching parameters." : "This protocol has no catalogued headers."}</p>}
  </div>;
}
