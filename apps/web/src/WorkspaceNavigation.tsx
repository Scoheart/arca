import {
  ChevronDown, MessageSquare, PanelLeft, Plus, Search, SlidersHorizontal, SquareTerminal, X,
} from "lucide-react";
import { useId, useLayoutEffect, useRef, useState, type Ref } from "react";
import { ProviderMark } from "./RequestSettings";
import type { Mode, Session } from "./settings";

const connectionLabels = {
  configured: "Configured",
  running: "Running",
  "needs-endpoint": "Endpoint needed",
  "needs-model": "Model needed",
  "needs-key": "API key needed",
};

export type ConnectionStatus = keyof typeof connectionLabels;

type NavigationProps = {
  mode: Mode;
  provider: string;
  modelTitle: string;
  modelDetail: string;
  connectionStatus: ConnectionStatus;
  historyOpen: boolean;
  settingsOpen: boolean;
  inert: boolean;
  historyToggle: Ref<HTMLButtonElement>;
  settingsToggle: Ref<HTMLButtonElement>;
  changeMode(mode: Mode): void;
  openModel(trigger: HTMLButtonElement): void;
  toggleHistory(): void;
  toggleSettings(trigger: HTMLButtonElement): void;
};

export function WorkspaceNavigation({
  mode, provider, modelTitle, modelDetail, connectionStatus, historyOpen, settingsOpen, inert,
  historyToggle, settingsToggle, changeMode, openModel, toggleHistory, toggleSettings,
}: NavigationProps) {
  const modelDescription = useId();
  const status = connectionLabels[connectionStatus];
  return <header className="top-bar" inert={inert}>
    <div className="top-left">
      <div className="brand"><img src="/arca.png" width={30} height={30} alt="" /><span>Arca</span></div>
      <button className="icon-button history-toggle" type="button" ref={historyToggle}
        title="History" aria-label="History" aria-expanded={historyOpen} aria-controls={historyOpen ? "history-panel" : undefined}
        onClick={toggleHistory}><PanelLeft size={19} /></button>
    </div>
    <nav className="mode-switch" aria-label="Run mode">
      <button type="button" aria-pressed={mode === "Request"} onClick={() => changeMode("Request")}>
        <SquareTerminal size={17} /> Request
      </button>
      <button type="button" aria-pressed={mode === "Chat"} onClick={() => changeMode("Chat")}>
        <MessageSquare size={17} /> Chat
      </button>
    </nav>
    <div className="top-right">
      <button type="button" className="model-pill" onClick={(event) => openModel(event.currentTarget)}
        aria-label="Select a model" aria-describedby={modelDescription}
        title={modelTitle + " · " + modelDetail + " · " + status}>
        <ProviderMark id={provider} size={28} />
        <span className="model-pill-label" id={modelDescription}>
          <strong>{modelTitle}</strong><small>{modelDetail}<span className="sr-only"> · {status}</span></small>
        </span>
        <span className="model-state" data-state={connectionStatus} aria-hidden="true"><i />{status}</span>
        <ChevronDown size={15} className="pill-chevron" />
      </button>
      <button type="button" className="icon-button settings-top" title="Request settings" aria-label="Request settings"
        ref={settingsToggle} aria-expanded={settingsOpen} aria-controls={settingsOpen ? "request-sidebar" : undefined}
        onClick={(event) => toggleSettings(event.currentTarget)}><SlidersHorizontal size={19} /></button>
    </div>
  </header>;
}

function relativeAge(timestamp: number) {
  const date = new Date(timestamp);
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
    : date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

type HistoryProps = {
  sessions: Session[];
  selected?: string;
  query: string;
  changeQuery(value: string): void;
  openSession(record: Session): void;
  newChat(): void;
  close(): void;
};

export function WorkspaceHistory({ sessions, selected, query, changeQuery, openSession, newChat, close }: HistoryProps) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [filter, setFilter] = useState<Mode | "All">("All");
  const needle = query.trim().toLowerCase();
  const rows = sessions.filter((session) => (filter === "All" || session.mode === filter) &&
    [session.title, session.mode, session.turns.at(-1)?.model].join(" ").toLowerCase().includes(needle));
  const startOfToday = new Date().setHours(0, 0, 0, 0);
  const groups = [
    { name: "Today", records: rows.filter((session) => session.updated >= startOfToday) },
    { name: "Earlier", records: rows.filter((session) => session.updated < startOfToday) },
  ];
  useLayoutEffect(() => { heading.current?.focus({ preventScroll: true }); }, []);

  function historyRow(record: Session) {
    const Icon = record.mode === "Chat" ? MessageSquare : SquareTerminal;
    const model = record.turns.at(-1)?.model;
    const match = needle ? record.title.toLowerCase().indexOf(needle) : -1;
    return <button type="button" className="history-row" key={record.id}
      aria-current={record.id === selected ? "true" : undefined} onClick={() => openSession(record)}>
      <span className="history-icon"><Icon size={17} /></span>
      <span className="history-summary">
        <strong>{match < 0 ? record.title : <>
          {record.title.slice(0, match)}<mark>{record.title.slice(match, match + needle.length)}</mark>
          {record.title.slice(match + needle.length)}
        </>}</strong>
        <small>{model || record.mode} · {relativeAge(record.updated)}</small>
      </span>
    </button>;
  }

  return <aside className="panel history-panel" id="history-panel" aria-labelledby="history-heading">
    <header className="panel-header">
      <h2 id="history-heading" tabIndex={-1} ref={heading}>History</h2>
      <button className="icon-button subtle-button" type="button" aria-label="Close history" title="Close history"
        onClick={close}><X size={19} /></button>
    </header>
    <div className="history-tools">
      <div className="search"><Search size={16} />
        <input placeholder="Search history" aria-label="Search history" value={query}
          onChange={(event) => changeQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== "Enter" || event.nativeEvent.isComposing || !needle || !rows[0]) return;
            event.preventDefault();
            openSession(rows[0]);
          }} />
        {query && <button type="button" className="icon-button subtle-button" aria-label="Clear history search"
          onClick={() => changeQuery("")}><X size={16} /></button>}
      </div>
      <div className="history-filters" aria-label="Filter history">
        {(["All", "Request", "Chat"] as const).map((mode) => <button type="button" key={mode}
          aria-pressed={mode === filter} onClick={() => setFilter(mode)}>{mode === "All" ? mode : mode + "s"}</button>)}
      </div>
    </div>
    <div className="history-body">
      {rows.length > 0 ? groups.map(({ name, records }) => records.length > 0 &&
        <section className="history-group" key={name}><h3>{name}</h3>{records.map(historyRow)}</section>)
        : <p className="panel-empty">{needle || (filter !== "All" && sessions.length)
        ? "No matching history." : "Your requests and chats will appear here."}</p>}
    </div>
    <footer className="panel-footer">
      <button className="button primary full" type="button" onClick={newChat}><Plus size={18} /> New chat</button>
    </footer>
  </aside>;
}
