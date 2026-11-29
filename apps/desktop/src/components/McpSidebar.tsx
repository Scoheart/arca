import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import type { InstallState } from "../hooks/useInstallState";
import type { McpCatalogCategory, SourceView } from "../lib/types";
import { DialogShell } from "./DialogShell";
import { EditIcon, FolderIcon, LayersIcon, PlusIcon, RefreshIcon, TagIcon, TrashIcon } from "./icons";
import { SidebarItem, SidebarSection, WorkspaceSidebar } from "./ResourceWorkspace";
import { ReviewDialog } from "./ReviewDialog";
import { useToast } from "./Toast";
import { IconButton } from "./ui";

export interface McpTagSummary {
  name: string;
  count: number;
}

export function McpCategoryIcon({ category, className }: { category: McpCatalogCategory; className: string }) {
  const Icon = category === "builtin" ? LayersIcon : FolderIcon;
  return <Icon className={className} />;
}

const CATEGORIES = ["builtin", "custom"] as const;

export function McpSidebar({
  category,
  counts,
  selectedTag,
  tags,
  onSelectCategory,
  onSelectTag,
  onManageTags,
  onCreate,
  footer,
}: {
  category: McpCatalogCategory;
  counts: Record<McpCatalogCategory, number>;
  selectedTag: string | null;
  tags: McpTagSummary[];
  onSelectCategory: (category: McpCatalogCategory) => void;
  onSelectTag: (tag: string | null) => void;
  onManageTags: (tag: string | null) => void;
  onCreate: () => void;
  footer: ReactNode;
}) {
  const { t } = useTranslation();

  return (
    <WorkspaceSidebar
      title="MCPs"
      count={counts.builtin + counts.custom}
      footer={footer}
      actions={
        <button className="btn-primary" type="button" onClick={onCreate}>
          <PlusIcon className="w-4 h-4" />
          <span>{t("desktop.sourcesSidebar.addMCPs")}</span>
        </button>
      }
    >
      <SidebarSection title={t("mcpLibrary.categories")}>
        {CATEGORIES.map((item) => (
          <SidebarItem
            key={item}
            active={item === category}
            icon={<McpCategoryIcon category={item} className="w-3.5 h-3.5" />}
            label={t(`mcpLibrary.${item}`)}
            count={counts[item]}
            onClick={() => onSelectCategory(item)}
          />
        ))}
      </SidebarSection>
      <SidebarSection
        title={t("desktop.sourcesSidebar.tags")}
        actions={
          <IconButton title={t("desktop.sourcesSidebar.createTag")} onClick={() => onManageTags(null)}>
            <PlusIcon className="w-3.5 h-3.5" />
          </IconButton>
        }
      >
        {tags.length === 0 ? (
          <div className="arca-sidebar-empty">{t("desktop.sourcesSidebar.noTags")}</div>
        ) : tags.map((tag) => {
          const active = selectedTag?.toLowerCase() === tag.name.toLowerCase();
          return (
            <SidebarItem
              key={tag.name}
              active={active}
              icon={<TagIcon className="w-3.5 h-3.5" />}
              label={tag.name}
              count={tag.count}
              onClick={() => onSelectTag(active ? null : tag.name)}
              actions={
                <IconButton
                  title={t("desktop.sourcesSidebar.editTag", { value0: tag.name })}
                  onClick={() => onManageTags(tag.name)}
                >
                  <EditIcon className="w-3.5 h-3.5" />
                </IconButton>
              }
            />
          );
        })}
      </SidebarSection>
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
