import { createPortal } from "react-dom";
import { LibraryCategories, LibraryContext, LibraryFilter, LibraryMode, libraryTitle, type LibraryFilters } from "./Library";
import { libraryLayout } from "../lib/libraryIndex";
import { readLocalSetting, writeLocalSetting } from "../lib/localSettings";
import { useTranslation } from "react-i18next";
import {
  createContext,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { AgentGlyph, agentName, isAgentVisible } from "./brandIcons";
import { Modal, SearchBar } from "./ui";
import { DialogFrame } from "./DialogShell";
import {
  MAX_SIDEBAR_WIDTH,
  MIN_SIDEBAR_WIDTH,
  SIDEBAR_WIDTH_STORAGE_KEY,
  clampSidebarWidth,
  parseSidebarWidth,
} from "../lib/resourceWorkspace";

interface SidebarResizeSession {
  previousCursor: string;
  previousUserSelect: string;
  onPointerMove: (event: PointerEvent) => void;
  onPointerUp: () => void;
}

interface WorkspaceResizeContextValue {
  actionHost: HTMLElement | null;
  isResizing: boolean;
  sidebarWidth: number;
  onPointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void;
  onKeyDown: (event: ReactKeyboardEvent<HTMLDivElement>) => void;
}

const WorkspaceResizeContext = createContext<WorkspaceResizeContextValue | null>(null);

export function ResourceWorkspace({
  sidebar,
  connections,
  title,
  description,
  overview,
  query,
  onQueryChange,
  searchPlaceholder,
  searchControls,
  listLabel,
  resultCount,
  toolbarActions,
  children,
  inspector,
  onInspectorClose,
}: {
  sidebar?: ReactNode;
  connections?: LibraryFilters;
  title?: string;
  description?: string;
  overview?: ReactNode;
  query: string;
  onQueryChange: (value: string) => void;
  searchPlaceholder: string;
  searchControls?: ReactNode;
  listLabel?: string;
  resultCount?: number;
  toolbarActions?: ReactNode;
  children: ReactNode;
  inspector?: ReactNode;
  onInspectorClose?: () => void;
}) {
  const library = useContext(LibraryContext);
  const [actionHost, setActionHost] = useState<HTMLDivElement | null>(null);
  const [mode, setMode] = useState(() => libraryLayout(readLocalSetting("arca.library.layout")));
  const hasSidebar = sidebar !== null && sidebar !== undefined;
  const [sidebarWidth, setSidebarWidth] = useState(() =>
    hasSidebar
      ? parseSidebarWidth(readLocalSetting(SIDEBAR_WIDTH_STORAGE_KEY))
      : MIN_SIDEBAR_WIDTH
  );
  const sidebarWidthRef = useRef(sidebarWidth);
  const resizeSessionRef = useRef<SidebarResizeSession | null>(null);
  const [isResizing, setIsResizing] = useState(false);
  const isInspectorOpen = Boolean(inspector);

  const persistSidebarWidth = useCallback((width: number) => {
    if (!hasSidebar) return;
    writeLocalSetting(SIDEBAR_WIDTH_STORAGE_KEY, String(width));
  }, [hasSidebar]);

  const updateSidebarWidth = useCallback((width: number) => {
    const nextWidth = clampSidebarWidth(width);
    sidebarWidthRef.current = nextWidth;
    setSidebarWidth(nextWidth);
    return nextWidth;
  }, []);

  const finishSidebarResize = useCallback(
    (persist: boolean) => {
      const session = resizeSessionRef.current;
      if (!session) return;

      resizeSessionRef.current = null;
      window.removeEventListener("pointermove", session.onPointerMove);
      window.removeEventListener("pointerup", session.onPointerUp);
      window.removeEventListener("pointercancel", session.onPointerUp);
      document.body.style.userSelect = session.previousUserSelect;
      document.body.style.cursor = session.previousCursor;
      setIsResizing(false);

      if (persist) persistSidebarWidth(sidebarWidthRef.current);
    },
    [persistSidebarWidth]
  );

  const onResizePointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;

      event.preventDefault();
      finishSidebarResize(true);
      const startWidth = sidebarWidthRef.current;
      const startX = event.clientX;
      const previousUserSelect = document.body.style.userSelect;
      const previousCursor = document.body.style.cursor;
      document.body.style.userSelect = "none";
      document.body.style.cursor = "col-resize";
      setIsResizing(true);

      const session: SidebarResizeSession = {
        previousCursor,
        previousUserSelect,
        onPointerMove: (moveEvent) => {
          updateSidebarWidth(startWidth + moveEvent.clientX - startX);
        },
        onPointerUp: () => finishSidebarResize(true),
      };

      resizeSessionRef.current = session;
      window.addEventListener("pointermove", session.onPointerMove);
      window.addEventListener("pointerup", session.onPointerUp);
      window.addEventListener("pointercancel", session.onPointerUp);
    },
    [finishSidebarResize, updateSidebarWidth]
  );

  const onResizeKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLDivElement>) => {
      let nextWidth: number | null = null;
      if (event.key === "ArrowLeft") nextWidth = sidebarWidthRef.current - 8;
      if (event.key === "ArrowRight") nextWidth = sidebarWidthRef.current + 8;
      if (event.key === "Home") nextWidth = MIN_SIDEBAR_WIDTH;
      if (event.key === "End") nextWidth = MAX_SIDEBAR_WIDTH;
      if (nextWidth === null) return;

      event.preventDefault();
      persistSidebarWidth(updateSidebarWidth(nextWidth));
    },
    [persistSidebarWidth, updateSidebarWidth]
  );

  useEffect(() => () => finishSidebarResize(true), [finishSidebarResize]);

  return (
    <WorkspaceResizeContext.Provider
      value={
        hasSidebar
          ? {
              actionHost,
              isResizing,
              sidebarWidth,
              onPointerDown: onResizePointerDown,
              onKeyDown: onResizeKeyDown,
            }
          : null
      }
    >
      <div
        className="arca-workspace"
        data-library={library?.active}
        data-layout={mode}
        data-sidebar={hasSidebar ? "true" : "false"}
        style={
          hasSidebar
            ? ({ "--arca-workspace-sidebar-width": `${sidebarWidth}px` } as CSSProperties)
            : undefined
        }
      >
        {sidebar}
        <section className="arca-workspace-stage">
          {library && <header className="library-header">
            <h1>{libraryTitle(library.active)}<span>{resultCount}</span></h1>
            <div className="library-primary" ref={setActionHost}/>
          </header>}
          {overview ?? (title && (
            <header className="arca-workspace-intro">
              <div>
                <h1>{title}</h1>
                {description && <p>{description}</p>}
              </div>
            </header>
          ))}
          <div className="arca-workspace-toolbar">
            {!library && listLabel && <h2 className="arca-workspace-list-heading">
              {listLabel}
              {typeof resultCount === "number" && <span>{resultCount}</span>}
            </h2>}
            {searchControls ? (
              <div className="arca-workspace-search-group">
                <SearchBar value={query} onChange={onQueryChange} placeholder={searchPlaceholder} />
                {searchControls}
              </div>
            ) : (
              <SearchBar value={query} onChange={onQueryChange} placeholder={searchPlaceholder} />
            )}
            {connections && <LibraryFilter data={connections}/>}
            {library && <LibraryMode mode={mode} change={next => {
              setMode(next);
              writeLocalSetting("arca.library.layout", next);
            }}/>}
            {toolbarActions && <div className="arca-workspace-actions">{toolbarActions}</div>}
          </div>
          <div className="arca-workspace-content">
            <div
              className="arca-workspace-scroll"
              role="region"
              aria-label={searchPlaceholder}
              aria-hidden={isInspectorOpen || undefined}
              inert={isInspectorOpen || undefined}
            >
              {connections && connections.total > 0 && connections.value !== "" && resultCount === 0
                ? <ResourceEmpty title="No matching assets" detail="Try another agent or clear the agent filter."
                    action={<button type="button" className="btn-secondary" onClick={() => connections.set("")}>Show all agents</button>} />
                : children}
            </div>
            {inspector && (
              <Modal
                ariaLabel="资源详情"
                layer="detail"
                onClose={() => onInspectorClose?.()}
              >
                {inspector}
              </Modal>
            )}
          </div>
        </section>
      </div>
    </WorkspaceResizeContext.Provider>
  );
}

export function WorkspaceSidebar({
  title,
  count,
  actions,
  footer,
  children,
}: {
  title: string;
  count: number;
  actions?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
}) {
  const resize = useContext(WorkspaceResizeContext);
  const library = useContext(LibraryContext);

  return (
    <aside className="arca-workspace-sidebar">
      {library ? <LibraryCategories/> : <div className="arca-workspace-sidebar-head">
        <strong>{title}</strong><span>{count}</span>
      </div>}
      {actions && (library && resize?.actionHost ? createPortal(actions, resize.actionHost)
        : <div className="arca-workspace-sidebar-actions">{actions}</div>)}
      <div className="arca-workspace-sidebar-scroll">{children}</div>
      {footer && <div className="arca-workspace-sidebar-footer">{footer}</div>}
      {resize && (
        <div
          className="arca-workspace-sidebar-resize"
          role="separator"
          aria-orientation="vertical"
          aria-label="调整侧边栏宽度"
          aria-valuemin={MIN_SIDEBAR_WIDTH}
          aria-valuemax={MAX_SIDEBAR_WIDTH}
          aria-valuenow={resize.sidebarWidth}
          tabIndex={0}
          data-resizing={resize.isResizing ? "true" : undefined}
          onPointerDown={resize.onPointerDown}
          onKeyDown={resize.onKeyDown}
        />
      )}
    </aside>
  );
}

/** The selected Provider/source stays visible while its resource cards scroll. */
export function ResourceOverview({
  eyebrow,
  title,
  description,
  icon,
  actions,
  children,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  icon: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="arca-resource-overview">
      <div className="arca-resource-overview-heading">
        <span className="arca-resource-overview-icon">{icon}</span>
        <div className="arca-resource-overview-identity">
          {eyebrow && <span className="arca-resource-overview-eyebrow">{eyebrow}</span>}
          <h1 title={title}>{title}</h1>
          {description && <p>{description}</p>}
        </div>
        {actions && <div className="arca-resource-overview-actions">{actions}</div>}
      </div>
      {children && <div className="arca-resource-overview-details">{children}</div>}
    </header>
  );
}

export function SidebarSection({
  title,
  actions,
  children,
}: {
  title: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="arca-sidebar-section">
      <div className="arca-sidebar-section-head">
        <span>{title}</span>
        {actions && <div className="arca-sidebar-section-actions">{actions}</div>}
      </div>
      <div className="arca-sidebar-section-list">{children}</div>
    </section>
  );
}

export function SidebarItem({
  active,
  icon,
  label,
  title,
  count,
  actions,
  onClick,
}: {
  active: boolean;
  icon: ReactNode;
  label: string;
  title?: string;
  count?: number;
  actions?: ReactNode;
  onClick: () => void;
}) {
  return (
    <div
      className="arca-sidebar-item group"
      data-active={active ? "true" : undefined}
      title={title ?? label}
      role="button"
      tabIndex={0}
      aria-pressed={active}
      onClick={onClick}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onClick();
        }
      }}
    >
      <span className="arca-sidebar-item-icon">{icon}</span>
      <span className="arca-sidebar-item-label">{label}</span>
      {typeof count === "number" && (
        <span className={`arca-sidebar-item-count ${actions ? "group-hover:hidden" : ""}`}>
          {count}
        </span>
      )}
      {actions && (
        <span
          className="arca-sidebar-item-actions hidden group-hover:flex"
          onClick={(event) => event.stopPropagation()}
        >
          {actions}
        </span>
      )}
    </div>
  );
}

export function ResourceGrid({ children }: { children: ReactNode }) {
  return <div className="arca-resource-grid" role="list">{children}</div>;
}

export function ResourceEmpty({
  icon,
  title,
  detail,
  action,
}: {
  icon?: ReactNode;
  title: string;
  detail?: string;
  action?: ReactNode;
}) {
  return (
    <div className="arca-resource-empty">
      {icon && <span className="arca-resource-empty-icon">{icon}</span>}
      <strong>{title}</strong>
      {detail && <span>{detail}</span>}
      {action}
    </div>
  );
}

export function ResourceInspector({
  title,
  subtitle,
  avatar,
  onClose,
  children,
  footerStart,
  footer,
}: {
  title: string;
  subtitle?: ReactNode;
  avatar: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footerStart?: ReactNode;
  footer?: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <DialogFrame
      kind="detail"
      title={title}
      subtitle={subtitle}
      leading={avatar}
      label={t("desktop.resourceWorkspace.details", { value0: title })}
      closeLabel={t("desktop.resourceWorkspace.closeDetails")}
      onClose={onClose}
      footerStart={footerStart}
      footerEnd={footer}
    >
      {children}
    </DialogFrame>
  );
}

export function InspectorSection({
  title,
  icon,
  children,
}: {
  title: string;
  icon?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="arca-inspector-section">
      <h3>
        {icon && <span aria-hidden="true">{icon}</span>}
        {title}
      </h3>
      {children}
    </section>
  );
}

export function InspectorMetrics({ children }: { children: ReactNode }) {
  return (
    <div className="arca-inspector-metrics" aria-label="资源指标">
      {children}
    </div>
  );
}

export function InspectorMetric({
  icon,
  label,
  value,
}: {
  icon: ReactNode;
  label: string;
  value: ReactNode;
}) {
  return (
    <div className="arca-inspector-metric" title={label}>
      <span className="arca-inspector-metric-icon" aria-hidden="true">{icon}</span>
      <span>
        <strong>{value}</strong>
        <small>{label}</small>
      </span>
    </div>
  );
}

export function InspectorField({
  label,
  icon,
  children,
  mono,
  action,
  wide,
}: {
  label: string;
  icon?: ReactNode;
  children: ReactNode;
  mono?: boolean;
  action?: ReactNode;
  wide?: boolean;
}) {
  return (
    <div className="arca-inspector-field" data-wide={wide ? "true" : undefined}>
      <span className="arca-inspector-field-icon" data-empty={!icon ? "true" : undefined} aria-hidden="true">{icon}</span>
      <span className="arca-inspector-field-label">{label}</span>
      <div className={["arca-inspector-field-value", mono && "arca-inspector-field-mono"].filter(Boolean).join(" ")}>{children}</div>
      {action && <div className="arca-inspector-field-action">{action}</div>}
    </div>
  );
}

export function AgentStack({ ids: allIds, max = 4 }: { ids: string[]; max?: number }) {
  const ids = allIds.filter(isAgentVisible);
  if (allIds.length > 0 && ids.length === 0) return null;
  if (ids.length === 0) return <span className="arca-resource-usage-empty">未连接</span>;
  const visible = ids.slice(0, max);
  return (
    <span className="arca-agent-stack" title={ids.map((id) => agentName(id)).join("、")}>
      <span className="arca-agent-stack-icons">
        {visible.map((id) => (
          <span className="arca-agent-stack-icon" key={id}>
            <AgentGlyph id={id} size={20} />
          </span>
        ))}
      </span>
      <span>{`${ids.length} 个 Agent`}</span>
    </span>
  );
}
