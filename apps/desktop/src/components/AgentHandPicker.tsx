import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { agentSearchRows, agentTypeLabel, type AgentGroup } from "../lib/agentSearch";
import { MAX_PINNED_AGENTS } from "../lib/pinnedAgents";
import type { AgentInfo } from "../lib/types";
import { AgentGlyph, declaredSurface, isAgentEntryVisible } from "./brandIcons";
import { DialogShell } from "./DialogShell";
import { ImeInput } from "./ImeInput";
import { CheckIcon, PinIcon, PinOffIcon, PlusIcon, SearchIcon, XIcon } from "./icons";
import { PinnedAgentDock } from "./PinnedAgentDock";
import { ToastNotice } from "./Toast";
import "./AgentHandPicker.css";

function displayType(agent: AgentInfo) {
  return agent.builtin ? agentTypeLabel(declaredSurface(agent.id) ?? agent.category) : "Custom";
}

export function AgentHandPicker({ agents: allAgents, agentLabels, pinnedIds, selectedAgentId, ready, saving, onSavePins, onSelect, onAdd, onClose }: {
  agents: AgentInfo[];
  agentLabels: ReadonlyMap<string, string>;
  pinnedIds: string[];
  selectedAgentId: string | null;
  ready: boolean;
  saving: boolean;
  onSavePins(ids: string[]): Promise<boolean>;
  onSelect(id: string): void;
  onAdd?: () => void;
  onClose(): void;
}) {
  const { t, i18n } = useTranslation();
  const copy = (en: string, zh: string) => i18n.language.startsWith("zh") ? zh : en;
  const agents = useMemo(() => allAgents.filter(isAgentEntryVisible), [allAgents]);
  const [group, setGroup] = useState<AgentGroup>("builtin");
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const [replacement, setReplacement] = useState<AgentInfo | null>(null);
  const [notice, setNotice] = useState<{ message: string; kind: "success" | "error" }>({ message: "", kind: "success" });
  const list = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const dock = useRef<HTMLDivElement>(null);
  const lock = useRef(false);
  const id = useId();
  const rows = useMemo(() => agentSearchRows(agents, pinnedIds, group, query, displayType), [agents, pinnedIds, group, query]);
  const current = Math.min(cursor, rows.length - 1);
  const hasQuery = Boolean(query.trim());
  const active = rows[current];
  useEffect(() => {
    const target = list.current?.querySelector<HTMLElement>('[data-highlighted="true"]');
    target?.scrollIntoView?.({ block: "nearest" });
  }, [current, rows]);
  useEffect(() => {
    if (replacement) dock.current?.querySelector<HTMLButtonElement>("button")?.focus();
  }, [replacement]);

  function search(text: string) {
    setQuery(text);
    setCursor(0);
    setReplacement(null);
    if (list.current) list.current.scrollTop = 0;
  }
  function select(agentId: string) {
    if (saving || lock.current || replacement) return;
    onClose();
    onSelect(agentId);
  }
  async function save(next: string[], agent: AgentInfo) {
    if (!ready || saving || lock.current) return;
    lock.current = true;
    try {
      const success = await onSavePins(next);
      setNotice(success ? { kind: "success", message: t("desktop.agentHandPicker.pinStateChanged", {
        value0: agent.name, value1: t(next.includes(agent.id) ? "desktop.agentHandPicker.pin" : "desktop.agentHandPicker.unpin"),
      }) } : { kind: "error", message: t("desktop.agentHandPicker.notSavedThePreviousPinnedStateWasRestored") });
    } catch {
      setNotice({ kind: "error", message: t("desktop.agentHandPicker.notSavedThePreviousPinnedStateWasRestored") });
    } finally {
      lock.current = false;
      setReplacement(null);
      input.current?.focus();
    }
  }
  function togglePin(agent: AgentInfo) {
    if (pinnedIds.includes(agent.id)) void save(pinnedIds.filter(key => key !== agent.id), agent);
    else if (pinnedIds.length >= MAX_PINNED_AGENTS) setReplacement(agent);
    else void save([...pinnedIds, agent.id], agent);
  }

  const searchField = <div className="agent-finder-field">
    <SearchIcon className="w-5 h-5"/>
    <ImeInput ref={input} data-modal-initial-focus type="search" autoComplete="off" autoCorrect="off"
      autoCapitalize="none" spellCheck={false} value={query} aria-label={copy("Search agents","搜索 Agent")}
      placeholder={copy("Search agents by name or ID", "搜索名称或 ID")} aria-controls={id}
      aria-activedescendant={active ? id + "-" + current : undefined}
      onChange={event => search(event.target.value)} onKeyDown={event => {
        if (event.altKey || event.metaKey || event.ctrlKey || replacement || saving) return;
        if (event.key === "Enter" && active) { event.preventDefault(); select(active.id); }
        if (rows.length && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
          event.preventDefault();
          setCursor((current + (event.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length);
        }
      }}/>
    {query && <button type="button" aria-label={copy("Clear search","清除搜索")} onClick={() => {
      search(""); input.current?.focus();
    }}><XIcon className="w-3.5 h-3.5"/></button>}
  </div>;

  const pinned = <div ref={dock} className="agent-finder-dock">
    <span>{copy("Pinned","常用")}</span>
    <PinnedAgentDock expanded agents={agents} agentLabels={agentLabels} ids={pinnedIds} selectedId={selectedAgentId}
      disabled={!ready || saving} replacementName={replacement ? agentLabels.get(replacement.id) ?? replacement.name : undefined}
      onReplace={index => {
        if (!replacement) return;
        const next = [...pinnedIds];
        next[index] = replacement.id;
        void save(next, replacement);
      }} onSelect={select} onEmpty={() => input.current?.focus()} onReorder={(next, key) => {
        const agent = agents.find(item => item.id === key);
        if (agent && next.join("\0") !== pinnedIds.join("\0")) void save(next, agent);
      }}/>
  </div>;
  return <DialogShell kind="picker" size="wide" layer="agent-hand" className="agent-finder"
    title={copy("Search agents","选择 Agent")} ariaLabel={copy("Search and pin agents","选择和置顶 Agent")}
    headerContent={searchField} closeLabel={copy("Close","关闭")} busy={saving}
    onClose={() => {
      if (replacement) { setReplacement(null); input.current?.focus(); }
      else onClose();
    }} footerStart={pinned} footerEnd={<span className="agent-finder-keys">
      <kbd>↑</kbd><kbd>↓</kbd>{copy("Move","导航")}<kbd>↵</kbd>{copy("Select","选择")}
    </span>}>
    <ToastNotice kind={notice.kind} message={notice.message}/>
    <div className="agent-finder-filters" role="group" aria-label={copy("Agent groups","Agent 分类")}>
      {([["builtin",copy("Built-in","内置")],["pinned",copy("Pinned","常用")],["custom",copy("Custom","自定义")]] as const)
        .map(([value, label]) => <button key={value} type="button" aria-pressed={!hasQuery && value === group}
          onClick={() => { setGroup(value); search(""); input.current?.focus(); }}>{label}</button>)}
      <span aria-live="polite">{rows.length} {hasQuery ? copy(rows.length === 1 ? "result" : "results","项") : copy(rows.length === 1 ? "agent" : "agents","个 Agent")}</span>
    </div>
    <div className="agent-finder-list" id={id} ref={list} role="group" aria-label={copy("Results","结果")} inert={Boolean(replacement)}
      onKeyDown={event => {
        if (!rows.length || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
        event.preventDefault();
        const next = (current + (event.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length;
        const column = (event.target as Element).closest(".agent-finder-pin") ? ".agent-finder-pin" : ".arca-agent-hand-select";
        list.current?.children[next]?.querySelector<HTMLButtonElement>(column)?.focus();
      }}>
      {rows.map((agent, index) => {
        const pinned = pinnedIds.includes(agent.id);
        const Pin = pinned ? PinOffIcon : PinIcon;
        const label = agentLabels.get(agent.id) ?? agent.name;
        const pinLabel = t(pinned ? "desktop.agentHandPicker.unpin" : "desktop.agentHandPicker.pin");
        return <div className="agent-finder-row" key={agent.id} data-highlighted={current === index || undefined}>
          <button type="button" className="arca-agent-hand-select" id={id+"-"+index} tabIndex={current === index ? 0 : -1}
            aria-label={copy("Select " + agent.name + " (" + agent.id + ")", "进入 " + agent.name + "（" + agent.id + "）")}
            aria-current={selectedAgentId === agent.id || undefined} onFocus={() => setCursor(index)}
            onClick={() => select(agent.id)}>
            <AgentGlyph id={agent.id} name={agent.name} size={33}/>
            <span className="agent-finder-identity"><strong>{agent.name}</strong><small>{agent.id}</small></span>
            {selectedAgentId === agent.id && <CheckIcon className="w-4 h-4"/>}
            <span className="agent-finder-type">{agent.builtin ? displayType(agent) : copy("Custom","自定义")}</span>
          </button>
          <button className="agent-finder-pin" type="button" aria-label={pinLabel + " " + label} title={pinLabel}
            tabIndex={current === index ? 0 : -1} onFocus={() => setCursor(index)}
            disabled={!ready || saving} onClick={() => togglePin(agent)} aria-pressed={pinned}>
            <Pin className="w-4 h-4"/>
          </button>
        </div>;
      })}
      {!hasQuery && group === "custom" && onAdd ? <button type="button" className="arca-agent-hand-select agent-finder-add"
        onClick={onAdd}><PlusIcon className="w-4 h-4"/>{copy("Add custom agent","添加自定义 Agent")}</button> : null}
      {!rows.length && (hasQuery || group !== "custom" || !onAdd) &&
        <p className="agent-finder-empty">{hasQuery ? copy("No matching agents","未找到匹配的 Agent") :
          copy("Pin an agent to keep it here.","置顶后会显示在这里")}</p>}
    </div>
    {replacement && <div className="agent-finder-replace">
      {copy("Choose a pin below to replace with ", "请选择下方要替换的置顶位 ") + replacement.name}
      <button type="button" onClick={() => { setReplacement(null); input.current?.focus(); }}>{copy("Cancel","取消")}</button>
    </div>}
  </DialogShell>;
}
