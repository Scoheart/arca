import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import type { InstallState } from "../hooks/useInstallState";
import { catalogCopyId, keyOf, transportOf } from "../lib/mcp";
import type { CatalogItem, McpCatalogCategory, McpIconPreferences, SourceView } from "../lib/types";
import { DialogShell } from "./DialogShell";
import { ChevronDownIcon, FolderIcon, LayersIcon, PlusIcon, RefreshIcon, TrashIcon } from "./icons";
import { McpAvatar } from "./McpIcon";
import { ResourceIcon } from "./resourcePresentation";
import { SidebarItem, SidebarSection, WorkspaceSidebar } from "./ResourceWorkspace";
import { ReviewDialog } from "./ReviewDialog";
import { useToast } from "./Toast";
import { IconButton } from "./ui";

export function McpCategoryIcon({ category, className }: { category: McpCatalogCategory | null; className: string }) {
  if (category === "builtin") return <LayersIcon className={className} />;
  if (category === "custom") return <FolderIcon className={className} />;
  return <ResourceIcon domain="mcp" className={className} />;
}

const MCP_PREVIEW_SIZE = 5;
const CATEGORIES = ["custom", "builtin"] as const;

function McpSidebarGroup({
  category, items, active, selectedId, iconPreferences, onSelectCategory, onSelectEntry,
}: {
  category: McpCatalogCategory;
  items: CatalogItem[];
  active: boolean;
  selectedId: string | null;
  iconPreferences: McpIconPreferences;
  onSelectCategory: (category: McpCatalogCategory) => void;
  onSelectEntry: (item: CatalogItem) => void;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const selected = items.find((item) => catalogCopyId(item.entry) === selectedId);
  const visible = expanded ? items : items.slice(0, MCP_PREVIEW_SIZE);
  if (!expanded && selected && !visible.includes(selected)) visible.push(selected);
  const hiddenCount = items.length - (expanded ? MCP_PREVIEW_SIZE : visible.length);
  const names = new Map<string, number>();
  for (const { entry } of items) {
    const name = entry.name.toLowerCase();
    names.set(name, (names.get(name) ?? 0) + 1);
  }
  const title = t(category === "builtin" ? "mcpLibrary.builtinMCPs" : "mcpLibrary.customMCPs");

  return (
    <SidebarSection title={(
      <button type="button" className="arca-mcp-sidebar-group" aria-pressed={active}
        onClick={() => onSelectCategory(category)}>
        <span>{title}</span><span className="arca-sidebar-item-count">{items.length}</span>
      </button>
    )}>
      {visible.map((item) => {
        const { entry } = item;
        const id = catalogCopyId(entry);
        const assetKey = keyOf(entry);
        const label = (names.get(entry.name.toLowerCase()) ?? 0) > 1
          ? `${entry.name} · ${transportOf(entry).toUpperCase()}`
          : entry.name;
        return <SidebarItem key={id} active={selectedId === id} label={label}
          icon={<McpAvatar assetKey={assetKey} entry={entry} preference={iconPreferences[assetKey]} size={18} />}
          onClick={() => onSelectEntry(item)} />;
      })}
      {hiddenCount > 0 && (
        <button type="button" className="arca-sidebar-more" aria-expanded={expanded}
          aria-label={t(expanded ? "mcpLibrary.collapseGroup" : "mcpLibrary.expandGroup", { group: title })}
          onClick={() => setExpanded((value) => !value)}>
          <ChevronDownIcon className="arca-sidebar-more-icon" />
          {expanded ? t("mcpLibrary.showLess") : t("mcpLibrary.showMore", { count: hiddenCount })}
        </button>
      )}
    </SidebarSection>
  );
}

export function McpSidebar({
  category,
  groups,
  selectedId,
  iconPreferences,
  onSelectCategory,
  onSelectEntry,
  onCreate,
  footer,
}: {
  category: McpCatalogCategory | null;
  groups: Record<McpCatalogCategory, CatalogItem[]>;
  selectedId: string | null;
  iconPreferences: McpIconPreferences;
  onSelectCategory: (category: McpCatalogCategory | null) => void;
  onSelectEntry: (item: CatalogItem) => void;
  onCreate: () => void;
  footer: ReactNode;
}) {
  const { t } = useTranslation();
  const count = groups.builtin.length + groups.custom.length;

  return (
    <WorkspaceSidebar
      title="MCPs"
      count={count}
      footer={footer}
      actions={
        <button className="btn-primary" type="button" onClick={onCreate}>
          <PlusIcon className="w-4 h-4" />
          <span>{t("desktop.sourcesSidebar.addMCPs")}</span>
        </button>
      }
    >
      <SidebarSection title={t("mcpLibrary.library")}>
        <SidebarItem active={category === null && !selectedId}
          icon={<McpCategoryIcon category={null} className="w-3.5 h-3.5" />}
          label={t("mcpLibrary.allMCPs")} count={count} onClick={() => onSelectCategory(null)} />
      </SidebarSection>
      {CATEGORIES.map((group) => (
        <McpSidebarGroup key={group} category={group} items={groups[group]} active={category === group}
          selectedId={selectedId} iconPreferences={iconPreferences}
          onSelectCategory={onSelectCategory} onSelectEntry={onSelectEntry} />
      ))}
    </WorkspaceSidebar>
  );
}

function displaySourceLocation(source: SourceView): string | null {
  if (!source.url) return source.path;
  try {
    const parsed = new URL(source.url);
    // Subscription credentials can live in URL userinfo or query parameters.
    return `${parsed.origin}${parsed.pathname}${parsed.search ? "?…" : ""}`;
  } catch {
    return null;
  }
}

export function McpSourcesDialog({ state, onClose }: { state: InstallState; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const toast = useToast();
  const [busyId, setBusyId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<SourceView | null>(null);
  const sources = state.sources.filter((source) => !source.managed)
    .sort((a, b) => a.name.localeCompare(b.name, i18n.resolvedLanguage));

  const updateSource = async (source: SourceView, action: "refresh" | "toggle") => {
    setBusyId(source.id);
    try {
      if (action === "refresh") {
        await state.refreshOneSource(source.id);
        toast.show({ kind: "success", msg: t("desktop.sourcesSidebar.refreshed", { value0: source.name }) });
      } else {
        await state.toggleSource(source.id, !source.enabled);
      }
    } catch (error) {
      toast.show({ kind: "error", msg: t("mcpLibrary.sourceUpdateFailed"), details: error });
    } finally {
      setBusyId(null);
    }
  };

  if (deleting) {
    return (
      <ReviewDialog
        title={t("desktop.sourcesSidebar.deleteSource")}
        subtitle={deleting.name}
        confirmLabel={t("desktop.sourcesSidebar.deleteSource")}
        onClose={() => setDeleting(null)}
        onConfirm={async () => {
          await state.deleteSource(deleting.id);
          toast.show({ kind: "success", msg: t("desktop.sourcesSidebar.sourceDeleted", { value0: deleting.name }) });
          setDeleting(null);
        }}
      >
        <p>{t("desktop.sourcesSidebar.deletesTheSourceRecordAndLocalCacheMCP")}</p>
      </ReviewDialog>
    );
  }

  return (
    <DialogShell kind="detail" size="wide" title={t("mcpLibrary.manageSources")} busy={busyId !== null} onClose={onClose}>
      {sources.length === 0 ? (
        <p className="text-sm text-[var(--text-secondary)]">{t("desktop.sourcesSidebar.noSources")}</p>
      ) : (
        <ul className="divide-y divide-[var(--border-hairline)] rounded-lg border border-[var(--border-hairline)]">
          {sources.map((source) => {
            const location = displaySourceLocation(source);
            const label = source.category === "builtin"
              ? t("mcpLibrary.builtin")
              : t(source.kind === "remote" ? "mcpLibrary.subscription" : "mcpLibrary.localFile");
            const status = !source.enabled
              ? t("mcpLibrary.disabledSource")
              : source.error
                ? t("mcpLibrary.sourceSyncFailed")
                : source.synced_at
                  ? t("mcpLibrary.sourceSynced", { date: new Date(source.synced_at).toLocaleString(i18n.resolvedLanguage) })
                  : null;
            return (
              <li key={source.id} className="flex items-center gap-2 px-3 py-2.5">
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-semibold" title={source.name}>{source.name}</div>
                  <div className="text-xs text-[var(--text-secondary)]">
                    {[label, t("mcpLibrary.count", { count: source.server_count }), status].filter(Boolean).join(" · ")}
                  </div>
                  {(location || source.url) && (
                    <div className="truncate font-mono text-xs text-[var(--text-tertiary)]" title={location ?? undefined}>
                      {location ?? t("mcpLibrary.sourceInvalidUrl")}
                    </div>
                  )}
                </div>
                <button type="button" className="btn-secondary shrink-0" onClick={() => void updateSource(source, "toggle")}>
                  {t(source.enabled ? "mcpLibrary.disableSource" : "mcpLibrary.enableSource")}
                </button>
                <IconButton title={t("desktop.sourcesSidebar.refreshSource")} onClick={() => void updateSource(source, "refresh")}>
                  <RefreshIcon className={busyId === source.id ? "h-4 w-4 animate-spin" : "h-4 w-4"} />
                </IconButton>
                <IconButton title={t("desktop.sourcesSidebar.deleteSource")} onClick={() => setDeleting(source)}>
                  <TrashIcon className="h-4 w-4" />
                </IconButton>
              </li>
            );
          })}
        </ul>
      )}
    </DialogShell>
  );
}
