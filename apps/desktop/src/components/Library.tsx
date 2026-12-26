import { Menu } from "@base-ui/react/menu";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { selectLibraryItems, type AgentFilter, type LibraryLayout } from "../lib/libraryIndex";
import { AgentGlyph, agentName, declaredSurface, isAgentVisible } from "./brandIcons";
import { RESOURCE_CATEGORIES, type ResourceCategoryId } from "./resourcePresentation";
import { ChevronDownIcon, TrashIcon } from "./icons";
import "./Library.css";

export const libraryTitle = (id: ResourceCategoryId) =>
  id === "agents" ? "Startup Agents" : id === "mcps" ? "MCP Servers" :
  RESOURCE_CATEGORIES.find(category => category.id === id)!.label;

export const LibraryContext = createContext<{
  active: ResourceCategoryId;
  navigate: (id: ResourceCategoryId) => void;
  openAgent: (id: string) => void;
  names: ReadonlyMap<string, string>;
} | null>(null);

function agentLabel(id: string, names?: ReadonlyMap<string, string>) {
  const name = agentName(id, names?.get(id));
  if (!names || ![...names].some(([otherId, other]) => otherId !== id && other === name)) return name;
  const surface = declaredSurface(id);
  const label = surface ? { desktop: "Desktop", cli: "CLI", plugin: "Extension", web: "Web", ide: "IDE" }[surface] : id;
  return name + " · " + label;
}

export function LibraryCategories() {
  const library = useContext(LibraryContext);
  if (!library) return null;
  return <nav className="library-categories" aria-label="Library">
    <h2>Library</h2>
    {(["models","mcps","skills","agents","subagents","hooks"] as const).map(id => {
      const { Icon } = RESOURCE_CATEGORIES.find(category => category.id === id)!;
      return <button key={id} type="button" aria-current={id === library.active ? "page" : undefined}
        onClick={() => library.navigate(id)}>
        <Icon className="w-4 h-4" /><span>{libraryTitle(id)}</span>
      </button>;
    })}
  </nav>;
}

export interface LibraryFilters {
  value: AgentFilter;
  set: (value: AgentFilter) => void;
  counts: ReadonlyMap<string, number>;
  unassigned: number;
  total: number;
}

export function useLibraryItems<T>(rows: T[], index: ReadonlyMap<string, string[]> | null, key: (item: T) => string | undefined) {
  const [value, set] = useState<AgentFilter>("");
  const result = useMemo(() => index && selectLibraryItems(rows, row => {
    const id = key(row);
    return id === undefined ? [] : index.get(id) ?? [];
  }, value, isAgentVisible), [rows, value, index, key]);
  return result ? { ...result, value, set } : undefined;
}

export function LibraryFilter({ data }: { data: LibraryFilters }) {
  const library = useContext(LibraryContext);
  const name = (id: string) => agentLabel(id, library?.names);
  const label = data.value === "" ? "All agents" : data.value === null ? "Unlinked" : name(data.value);
  const agents = [...data.counts.keys()].sort((a,b) => name(a).localeCompare(name(b)));
  return <Menu.Root modal={false}>
    <Menu.Trigger className="library-filter" data-filtered={data.value !== "" || undefined} aria-label={"Filter by agent · " + label}>
      {data.value && <AgentGlyph id={data.value} name={label} size={17} />}
      <span>{label}</span><ChevronDownIcon className="w-3 h-3"/>
    </Menu.Trigger>
    <Menu.Portal>
      <Menu.Positioner className="library-popup" sideOffset={6} align="end">
        <Menu.Popup aria-label="Filter by agent">
          {(["", null, ...agents] as AgentFilter[]).map(id => <Menu.Item key={id === null ? "none" : "agent-" + id}
            data-selected={id === data.value || undefined} onClick={() => data.set(id)}>
            {id && <AgentGlyph id={id} name={name(id)} size={19}/>}
            <span>{id === null ? "Unlinked" : id === "" ? "All agents" : name(id)}</span>
            <small>{id === null ? data.unassigned : id === "" ? data.total : data.counts.get(id)}</small>
          </Menu.Item>)}
        </Menu.Popup>
      </Menu.Positioner>
    </Menu.Portal>
  </Menu.Root>;
}

export function LibraryMode({ mode, change }: { mode: LibraryLayout; change: (mode: LibraryLayout) => void }) {
  return <div className="library-mode" role="group" aria-label="Library layout">
    {(["list","grid"] as const).map(value => <button type="button" key={value} title={value === "list" ? "List" : "Grid"}
      aria-pressed={value === mode} onClick={() => change(value)}>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" fill="none">
        {value === "list" ? <path d="M3 5h.5M7 5h10M3 10h.5M7 10h10M3 15h.5M7 15h10"/> :
          [3,11.5].flatMap(x => [3,11.5].map(y => <rect key={x+"-"+y} x={x} y={y} width="5.5" height="5.5" rx="1.4"/>))}
      </svg>
    </button>)}
  </div>;
}

export function LinkedAgents({ ids = [], detail = false }: { ids?: string[]; detail?: boolean }) {
  const library = useContext(LibraryContext);
  const agents = [...new Set(ids)].filter(isAgentVisible);
  if (!library) return null;
  const name = (id: string) => agentLabel(id, library.names);
  if (detail && !agents.length) return null;
  const visible = detail ? agents : agents.slice(0,3);
  return <div className={detail ? "library-linked-detail" : "library-linked"} role="group" aria-label="Linked agents">
    {detail && <strong>Linked agents</strong>}
    {!ids.length && <span className="library-unlinked">Unlinked</span>}
    {visible.map(id => <button type="button" key={id} title={name(id)} aria-label={"Open " + name(id)}
      onClick={() => library.openAgent(id)}>
      <AgentGlyph id={id} name={name(id)} size={detail ? 21 : 22}/>
      {detail && <span>{name(id)}</span>}
    </button>)}
    {agents.length > visible.length && <Menu.Root modal={false}>
      <Menu.Trigger className="library-more" aria-label="All linked agents">+{agents.length-visible.length}</Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner className="library-popup" align="end" sideOffset={6}>
          <Menu.Popup aria-label="Linked agents">
            {agents.map(id => <Menu.Item key={id} onClick={() => library.openAgent(id)}>
              <AgentGlyph id={id} name={name(id)} size={20}/><span>{name(id)}</span>
            </Menu.Item>)}
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>}
  </div>;
}

export function DefinitionEntry({ icon, title, caption, meta, selected, onOpen, onRemove }: {
  icon: ReactNode; title: string; caption: string; meta: ReactNode;
  selected: boolean; onOpen(): void; onRemove(): void;
}) {
  return <article className="library-definition" data-selected={selected || undefined} role="listitem">
    <button className="library-definition-open" type="button" onClick={onOpen} aria-label={"Open " + title}>
      <span className="library-definition-icon">{icon}</span>
      <span className="library-definition-copy"><strong>{title}</strong><small>{caption}</small></span>
      <span className="library-definition-meta">{meta}</span>
    </button>
    <div className="arca-model-card-actions">
      <button type="button" className="arca-model-card-action arca-model-card-delete" title={"Delete " + title}
        aria-label={"Delete " + title} onClick={onRemove}><TrashIcon className="w-4 h-4"/></button>
    </div>
  </article>;
}
