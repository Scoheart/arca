import { LinkedAgents, useLibraryItems } from "./Library";
import { ResourceIcon } from "./resourcePresentation";
import { useState, useMemo, useCallback, useEffect, useRef, useDeferredValue, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { InstallState } from "../hooks/useInstallState";
import type { ConsumptionState } from "../hooks/useConsumptionState";
import type { CatalogItem, McpCatalogCategory, McpIconPreference, RegistryEntry, RegistryOrigin, ResourceNavigationIntent } from "../lib/types";
import { catalogCopyId, keyOf, MAX_MCP_TAG_LEN, MAX_MCP_TAGS_PER_ASSET, resolveMcpTags, transportOf } from "../lib/mcp";
import { linkedAgentIndex, observedAgentIndex } from "../lib/consumption";
import { exportEffectiveDialog } from "../lib/api";
import { useMcpIconPreferences } from "../hooks/useMcpIconPreferences";
import { useMcpTags } from "../hooks/useMcpTags";
import { formatError } from "../lib/format";
import { REDACTED_VALUE, redactSensitiveConfig } from "../lib/resourceWorkspace";
import { openUrl } from "@tauri-apps/plugin-opener";
import { McpCategoryIcon, McpSidebar, McpSourcesDialog } from "./McpSidebar";
import { FormSelect } from "./FormSelect";
import { agentName } from "./brandIcons";
import {
  CheckIcon,
  CopyIcon,
  EditIcon,
  ExternalLinkIcon,
  DownloadIcon,
  LanguageIcon,
  PlusIcon,
  SlidersIcon,
  TagIcon,
  TerminalIcon,
  TrashIcon,
  XIcon,
} from "./icons";
import { DialogFrame } from "./DialogShell";
import { ImeInput, isImeKey } from "./ImeInput";
import { IconButton } from "./ui";
import { McpAvatar } from "./McpIcon";
import { McpIconPickerDialog } from "./McpIconPickerDialog";
import { appendMcpTag, McpTagManagerDialog, McpTagPickerDialog } from "./McpTagEditor";
import { ResourceState } from "./ResourceState";
import { useToast } from "./Toast";
import { AssetOperationReviewDialog } from "./AssetOperationReviewDialog";
import { RegistryEditPage } from "./RegistryEditPage";
import {
  ResourceOverview,
  ResourceWorkspace,
} from "./ResourceWorkspace";

interface RegistryViewProps {
  state: InstallState;
  consumptionState?: ConsumptionState;
  intent?: Extract<ResourceNavigationIntent, { domain: "mcp" }>;
  onIntentConsumed?(id: number): void;
  onCreate: () => void;
  suppressOperationReview?: boolean;
  onRetryLoad?(): Promise<void>;
  retryLoadDisabled?: boolean;
}

/** Origin buckets — still used to decide which entries are user-deletable. */
type OriginBucket = "remote" | "local" | "manual" | "discovered";
/** Classify an entry's origin into a bucket. Entries with no origin, or a
 *  legacy/unknown kind, fall into "discovered" (scanned-from-machine). */
function bucketOf(entry: RegistryEntry): OriginBucket {
  const k = entry.origin?.kind;
  if (k === "remote") return "remote";
  if (k === "local") return "local";
  if (k === "manual") return "manual";
  return "discovered";
}

/** User-owned entries (手动添加 / 自动探索) can be deleted here.
 *  Source-owned entries can still be edited: saving creates a higher-priority
 *  manual override while leaving the subscribed/local source untouched. */
function isUserOwned(entry: RegistryEntry): boolean {
  const b = bucketOf(entry);
  return b === "manual" || b === "discovered";
}

function endpointOf(entry: RegistryEntry): { text: string; link: boolean } {
  if (entry.config.http?.url) return { text: entry.config.http.url, link: true };
  if (entry.config.stdio) {
    const { command, args } = entry.config.stdio;
    return { text: [command, ...(args ?? [])].join(" "), link: false };
  }
  return { text: entry.description || "—", link: false };
}

function repoLinkLabel(url: string, fallback: string): string {
  try {
    const host = new URL(url).hostname.toLowerCase();
    if (host === "github.com" || host.endsWith(".github.com")) return "GitHub";
  } catch {
    // Fall back to generic label for non-standard URLs.
  }
  return fallback;
}

function displayMcpConfig(entry: RegistryEntry): unknown {
  if (entry.config.http) return redactSensitiveConfig(entry.config.http);
  if (entry.config.stdio) return redactSensitiveConfig(entry.config.stdio);
  return redactSensitiveConfig(entry.config);
}

function renderHighlightedJson(value: unknown): ReactNode[] {
  const raw = JSON.stringify(value, null, 2) ?? "";
  const tokenRegex = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  const nodes: ReactNode[] = [];
  let cursor = 0;
  let match: RegExpExecArray | null;
  let idx = 0;

  while ((match = tokenRegex.exec(raw)) !== null) {
    if (match.index > cursor) {
      nodes.push(<span key={`p-${idx++}`} className="arca-syn-punct">{raw.slice(cursor, match.index)}</span>);
    }
    const [full, quoted, colon, keyword] = match;
    if (quoted && colon) {
      nodes.push(<span key={`k-${idx++}`} className="arca-syn-key">{quoted}</span>);
      nodes.push(<span key={`c-${idx++}`} className="arca-syn-punct">{colon}</span>);
    } else if (quoted) {
      if (quoted === `"${REDACTED_VALUE}"`) {
        nodes.push(<span key={`sec-${idx++}`} className="arca-syn-secret">{REDACTED_VALUE}</span>);
      } else {
        nodes.push(<span key={`s-${idx++}`} className="arca-syn-str">{quoted}</span>);
      }
    } else if (keyword) {
      nodes.push(<span key={`kw-${idx++}`} className="arca-syn-num">{keyword}</span>);
    } else {
      nodes.push(<span key={`n-${idx++}`} className="arca-syn-num">{full}</span>);
    }
    cursor = match.index + full.length;
  }

  if (cursor < raw.length) {
    nodes.push(<span key={`p-${idx++}`} className="arca-syn-punct">{raw.slice(cursor)}</span>);
  }
  return nodes;
}

/** Short human label for an origin, for the "被『X』覆盖" tooltip. */
function originLabel(origin: RegistryOrigin | undefined, sourceName: (id: string) => string): string {
  if (!origin) return "其它来源";
  if (origin.kind === "manual") return "手动添加";
  if (origin.kind === "discovered") return origin.agent ? agentName(origin.agent) : "自动探索";
  const label = origin.source ? sourceName(origin.source) : "";
  return label || (origin.kind === "remote" ? "订阅" : "本地");
}

const serverLinkKey = (item: CatalogItem) => item.in_effect ? keyOf(item.entry) : undefined;

export function RegistryView({ state, consumptionState, intent, onIntentConsumed, onCreate, suppressOperationReview = false, onRetryLoad, retryLoadDisabled = false }: RegistryViewProps) {
  const { t } = useTranslation();
  const { catalog, entries, sources } = state;
  const toast = useToast();
  const mcpIcons = useMcpIconPreferences();
  const mcpTags = useMcpTags();

  const [q, setQ] = useState("");
  const deferredQuery = useDeferredValue(q);
  const [selectedCategory, setSelectedCategory] = useState<McpCatalogCategory | null>(null);
  const [selectedTag, setSelectedTag] = useState<string | null>(null);
  const [managingSources, setManagingSources] = useState(false);
  const [detail, setDetail] = useState<CatalogItem | null>(null);
  const [editingDetail, setEditingDetail] = useState(false);
  const [iconPickerEntry, setIconPickerEntry] = useState<RegistryEntry | null>(null);
  const [tagPickerEntry, setTagPickerEntry] = useState<RegistryEntry | null>(null);
  const [tagManagerState, setTagManagerState] = useState<{ open: boolean; initialTag: string | null }>({
    open: false,
    initialTag: null,
  });
  const lastConsumedIntentId = useRef<number | null>(null);
  const observedAgents = useMemo(
    () => observedAgentIndex(consumptionState?.inventory ?? null, "mcp"),
    [consumptionState?.inventory],
  );
  const linked = useMemo(
    () => linkedAgentIndex(consumptionState?.inventory ?? null, "mcp"),
    [consumptionState?.inventory],
  );

  const sourceName = useCallback(
    (id: string) => id === "builtin" ? t("mcpLibrary.builtin") : sources.find((s) => s.id === id)?.name ?? id,
    [sources, t]
  );

  // For each composite key, the origin of the in-effect (winning) copy — used to
  // tell an overridden card which source actually takes effect.
  const winningOriginByKey = useMemo(() => {
    const m = new Map<string, RegistryOrigin | undefined>();
    for (const item of catalog) {
      if (item.in_effect) m.set(keyOf(item.entry), item.entry.origin);
    }
    return m;
  }, [catalog]);

  const sortedCatalog = useMemo(() => {
    const collator = new Intl.Collator(undefined, { sensitivity: "base" });
    return [...catalog].sort((a, b) =>
      collator.compare(a.entry.name, b.entry.name) ||
      transportOf(a.entry).localeCompare(transportOf(b.entry)) ||
      Number(b.in_effect) - Number(a.in_effect),
    );
  }, [catalog]);
  const groups = useMemo(() => {
    const grouped: Record<McpCatalogCategory, CatalogItem[]> = { builtin: [], custom: [] };
    for (const item of sortedCatalog) grouped[item.category].push(item);
    return grouped;
  }, [sortedCatalog]);
  const categoryItems = selectedCategory === null ? sortedCatalog : groups[selectedCategory];

  const { tagSummary, availableTags } = useMemo(() => {
    const categoryTags = new Map<string, { name: string; count: number }>();
    const allTags = new Map<string, string>();
    for (const item of catalog) {
      for (const tag of resolveMcpTags(item.entry, mcpTags.tagsByKey)) {
        const folded = tag.toLowerCase();
        if (!allTags.has(folded)) allTags.set(folded, tag);
        if (selectedCategory !== null && item.category !== selectedCategory) continue;
        const existing = categoryTags.get(folded);
        if (existing) existing.count += 1;
        else categoryTags.set(folded, { name: tag, count: 1 });
      }
    }
    const collator = new Intl.Collator(undefined, { sensitivity: "base" });
    return {
      tagSummary: [...categoryTags.values()].sort((a, b) => collator.compare(a.name, b.name)),
      availableTags: [...allTags.values()].sort(collator.compare),
    };
  }, [catalog, selectedCategory, mcpTags.tagsByKey]);

  const activeTagSummary = useMemo(
    () => tagSummary.find((item) => item.name.toLowerCase() === selectedTag),
    [tagSummary, selectedTag],
  );

  const searchIndex = useMemo(() => {
    return categoryItems.map((item) => {
      const tags = resolveMcpTags(item.entry, mcpTags.tagsByKey);
      return {
        item,
        tags: tags.map((tag) => tag.toLowerCase()),
        text: `${item.entry.name}\n${item.entry.description}\n${tags.join("\n")}`.toLowerCase(),
      };
    });
  }, [categoryItems, mcpTags.tagsByKey]);

  // Every catalog copy can be edited. Source-owned edits are materialized as a
  // manual override by the central lifecycle planner; deletion remains limited
  // to user-owned copies.
  const deletable = useCallback((entry: RegistryEntry) => isUserOwned(entry), []);

  const deleteEntry = useCallback(
    async (entry: RegistryEntry) => {
      if (!deletable(entry) || !consumptionState) return;
      try {
        const sourceId = entry.origin?.source ?? entry.origin?.kind;
        await consumptionState.planDelete(
          { domain: "mcp", key: keyOf(entry) },
          sourceId,
        );
      } catch (e) {
        toast.show({ kind: "error", msg: `无法删除 MCP「${entry.name}」`, details: e });
      }
    },
    [consumptionState, deletable, toast]
  );

  const visible = useMemo(() => {
    const needle = deferredQuery.trim().toLowerCase();
    return searchIndex.filter((row) => (selectedTag === null || row.tags.includes(selectedTag)) &&
      (!needle || row.text.includes(needle))).map((row) => row.item);
  }, [deferredQuery, searchIndex, selectedTag]);
  const connections = useLibraryItems(visible, linked, serverLinkKey);
  const filtered = connections?.items ?? visible;
  const selectedId = detail ? catalogCopyId(detail.entry) : null;
  const cards = useMemo(() => filtered.map((item) => {
    const assetKey = keyOf(item.entry);
    return (
      <div role="listitem" key={catalogCopyId(item.entry)} className="arca-model-card arca-mcp-card">
        <RegistryCard
          item={item}
          tags={resolveMcpTags(item.entry, mcpTags.tagsByKey)}
          iconPreference={mcpIcons.preferences[assetKey]}
          selected={selectedId === catalogCopyId(item.entry)}
          installedAgents={item.in_effect ? observedAgents.get(assetKey) ?? [] : []}
          linkedAgents={linked && item.in_effect ? linked.get(assetKey) ?? [] : undefined}
          sourceName={sourceName}
          onOpen={() => { setEditingDetail(false); setDetail(item); }}
          onEditTags={() => setTagPickerEntry(item.entry)}
          onDelete={consumptionState && deletable(item.entry) && item.in_effect ? () => void deleteEntry(item.entry) : undefined}
        />
      </div>
    );
  }), [filtered, mcpTags.tagsByKey, mcpIcons.preferences, selectedId, observedAgents, linked, sourceName, consumptionState, deletable, deleteEntry]);

  useEffect(() => {
    if (!intent || state.loading || lastConsumedIntentId.current === intent.id) return;
    lastConsumedIntentId.current = intent.id;
    if (intent.kind === "create") {
      setDetail(null);
      setEditingDetail(false);
      setSelectedCategory("custom");
      setSelectedTag(null);
      onCreate();
      onIntentConsumed?.(intent.id);
      return;
    }
    const item = catalog.find(
      (candidate) =>
        candidate.entry.name === intent.name &&
        transportOf(candidate.entry) === intent.transport &&
        candidate.in_effect,
    ) ?? catalog.find(
      (candidate) => candidate.entry.name === intent.name && transportOf(candidate.entry) === intent.transport,
    );
    setQ("");
    setSelectedCategory(item?.category ?? null);
    setSelectedTag(null);
    setDetail(item ?? null);
    setEditingDetail(false);
    if (!item) toast.show({ kind: "error", msg: `未找到 MCP“${intent.name}”。` });
    onIntentConsumed?.(intent.id);
  }, [catalog, intent, onCreate, onIntentConsumed, state.loading, toast]);

  useEffect(() => {
    if (selectedTag !== null && !activeTagSummary && !state.loading) setSelectedTag(null);
  }, [selectedTag, state.loading, activeTagSummary]);

  const changeQuery = (value: string) => {
    setDetail(null);
    setEditingDetail(false);
    setQ(value);
  };

  const changeCategory = (next: McpCatalogCategory | null) => {
    setDetail(null);
    setEditingDetail(false);
    setSelectedTag(null);
    setSelectedCategory(next);
  };

  const changeTag = (tag: string) => {
    setDetail(null);
    setEditingDetail(false);
    setSelectedTag(tag || null);
  };

  const closeDetail = useCallback(() => {
    setDetail(null);
    setEditingDetail(false);
  }, []);

  useEffect(() => {
    if (!detail || state.loading || state.registryError) return;
    const stillExists = catalog.some((item) => catalogCopyId(item.entry) === selectedId);
    if (!stillExists) closeDetail();
  }, [catalog, detail, selectedId, state.loading, state.registryError, closeDetail]);

  const doExport = useCallback(async () => {
    try {
      const path = await exportEffectiveDialog();
      if (path) toast.show({ kind: "success", msg: `已导出 ${entries.length} 项 → ${path}` });
    } catch (e) {
      toast.show({ kind: "error", msg: "导出失败：" + formatError(e) });
    }
  }, [entries.length, toast]);

  const reviewingMcpDeletion = !editingDetail && !suppressOperationReview
    && consumptionState?.plan?.kind === "delete-asset"
    && consumptionState.plan.domain_plan.domain === "mcp";

  return (
    <div className="arca-registry-workspace">
      <ResourceWorkspace connections={connections}
      overview={selectedCategory &&
        <ResourceOverview
          title={t(selectedCategory === null ? "mcpLibrary.allMCPs" : `mcpLibrary.${selectedCategory}MCPs`)}
          description={
            t(selectedCategory === null ? "mcpLibrary.description"
              : selectedCategory === "builtin" ? "mcpLibrary.builtinDescription" : "mcpLibrary.customDescription")
          }
          icon={<McpCategoryIcon category={selectedCategory} className="w-6 h-6" />}
        />
      }
      sidebar={
        <McpSidebar
          category={selectedCategory}
          groups={groups}
          selectedId={selectedId}
          iconPreferences={mcpIcons.preferences}
          onSelectCategory={changeCategory}
          onSelectEntry={(item) => {
            changeCategory(item.category);
            setQ("");
            setDetail(item);
          }}
          onCreate={() => {
            changeCategory("custom");
            onCreate();
          }}
          footer={
            <>
              <button className="btn-ghost" type="button" onClick={() => setManagingSources(true)} aria-haspopup="dialog">
                <SlidersIcon className="w-4 h-4" />
                {t("mcpLibrary.manageSources")}
              </button>
              <button className="btn-ghost" type="button" onClick={doExport} disabled={entries.length === 0}>
                <DownloadIcon className="w-4 h-4" />
                <span className="min-w-0 truncate">{t("mcpLibrary.exportConfig")}</span>
              </button>
            </>
          }
        />
      }
      query={q}
      onQueryChange={changeQuery}
      searchPlaceholder={t("mcpLibrary.search")}
      searchControls={
        <div className="arca-mcp-tag-filter">
          <FormSelect
            ariaLabel={t("mcpLibrary.filterByTag")}
            title={activeTagSummary?.name ?? t("mcpLibrary.allTags")}
            value={activeTagSummary ? selectedTag ?? "" : ""}
            disabled={tagSummary.length === 0}
            options={[
              { value: "", label: t("mcpLibrary.allTags") },
              ...tagSummary.map(({ name, count }) => ({ value: name.toLowerCase(), label: `${name} · ${count}` })),
            ]}
            onChange={changeTag}
          />
          <IconButton title={t("desktop.sourcesSidebar.manageTags")}
            onClick={() => setTagManagerState({ open: true, initialTag: activeTagSummary?.name ?? null })}>
            <TagIcon className="w-4 h-4" />
          </IconButton>
        </div>
      }
      listLabel="MCPs"
      resultCount={filtered.length}
      inspector={
        reviewingMcpDeletion ? undefined : detail && editingDetail && consumptionState ? (
          <RegistryEditPage
            state={state}
            consumptionState={consumptionState}
            name={detail.entry.name}
            entry={detail.entry}
            iconPreference={mcpIcons.preferences[keyOf(detail.entry)]}
            resolvedTags={resolveMcpTags(detail.entry, mcpTags.tagsByKey)}
            availableTags={availableTags}
            onTagsSync={(assetKey, nextTags) => mcpTags.setTags(assetKey, nextTags)}
            transport={transportOf(detail.entry)}
            presentation="inspector"
            onBack={closeDetail}
          />
        ) : detail ? (
          <RegistryDetail
            entry={detail.entry}
            inEffect={detail.in_effect}
            tags={resolveMcpTags(detail.entry, mcpTags.tagsByKey)}
            availableTags={availableTags}
            tagsSaving={mcpTags.busyKey === keyOf(detail.entry)}
            iconPreference={mcpIcons.preferences[keyOf(detail.entry)]}
            overriddenBy={
              detail.in_effect
                ? undefined
                : originLabel(winningOriginByKey.get(keyOf(detail.entry)), sourceName)
            }
            onOpenEffective={detail.in_effect ? undefined : (() => {
              const activeItem = catalog.find(
                (candidate) => keyOf(candidate.entry) === keyOf(detail.entry) && candidate.in_effect,
              );
              return activeItem ? () => {
                setSelectedCategory(activeItem.category);
                setSelectedTag(null);
                setEditingDetail(false);
                setDetail(activeItem);
              } : undefined;
            })()}
            installedAgents={observedAgents.get(keyOf(detail.entry)) ?? []}
            linkedAgents={linked?.get(keyOf(detail.entry))}
            sourceName={sourceName}
            onClose={closeDetail}
            onCustomizeIcon={() => setIconPickerEntry(detail.entry)}
            onSaveTags={async (nextTags) => {
              const targetKey = keyOf(detail.entry);
              try {
                await mcpTags.setTags(targetKey, nextTags);
              } catch (e) {
                toast.show({ kind: "error", msg: `保存「${detail.entry.name}」标签失败`, details: e });
              }
            }}
            onEdit={
              consumptionState
                ? () => setEditingDetail(true)
                : undefined
            }
            onDelete={deletable(detail.entry) && detail.in_effect ? () => void deleteEntry(detail.entry) : undefined}
          />
        ) : undefined
      }
      onInspectorClose={closeDetail}
    >
      {consumptionState?.plan && !editingDetail && !suppressOperationReview ? (
        <AssetOperationReviewDialog
          plan={consumptionState.plan}
          assetDisplayNames={detail ? { [`mcp:${keyOf(detail.entry)}`]: detail.entry.name } : undefined}
          agentDisplayNames={Object.fromEntries(consumptionState.plan.affected_agent_ids.map((id) => [id, agentName(id)]))}
          busy={consumptionState.committing}
          error={consumptionState.error}
          onCancel={consumptionState.cancel}
          onCommit={async () => {
            const kind = consumptionState.plan?.kind;
            let convergenceError: unknown = null;
            try {
              await consumptionState.commit();
            } catch (error) {
              if (typeof error !== "object" || error === null
                || !("code" in error) || error.code !== "pending_convergence") {
                // A failed central commit keeps the review and its error visible.
                return;
              }
              // Core committed the central deletion; only Agent projection is pending.
              convergenceError = error;
            }
            if (kind === "delete-asset") {
              closeDetail();
              setIconPickerEntry(null);
            }
            const refreshError: unknown = await state.refreshRegistry().then(() => null, (error) => error);
            toast.show({
              kind: convergenceError || refreshError ? "warning" : "success",
              msg: convergenceError
                ? kind === "delete-asset"
                  ? "MCP 已从中央库删除，部分 Agent 尚未同步完成，请在对应 Agent 页面处理。"
                  : "MCP 已保存，部分 Agent 尚未同步完成，请在对应 Agent 页面处理。"
                : refreshError ? "MCP 操作已完成，列表刷新失败"
                  : kind === "delete-asset" ? "MCP 资产已删除。" : "MCP 资产已保存。",
              details: convergenceError && refreshError ? { convergence: convergenceError, refresh: refreshError }
                : convergenceError ?? refreshError,
            });
          }}
        />
      ) : null}
      {state.loading ? (
        <ResourceState kind="loading" title="正在读取 MCP…" />
      ) : state.registryError && catalog.length === 0 ? (
        <ResourceState
          kind="read-error"
          icon={<ResourceIcon domain="mcp" className="w-6 h-6" />}
          title="读取 MCP 失败"
          detail={state.registryError}
          action={(
            <button
              type="button"
              className="btn-secondary"
              disabled={retryLoadDisabled}
              onClick={() => void (onRetryLoad?.() ?? state.refreshRegistry()).catch(() => undefined)}
            >
              重试
            </button>
          )}
        />
      ) : categoryItems.length === 0 ? (
        <ResourceState
          kind="empty"
          icon={<McpCategoryIcon category={selectedCategory} className="w-6 h-6" />}
          title={t(selectedCategory === null ? "mcpLibrary.empty"
            : selectedCategory === "builtin" ? "mcpLibrary.emptyBuiltin" : "mcpLibrary.emptyCustom")}
          detail={selectedCategory === "custom" ? t("mcpLibrary.customEmptyHint") : undefined}
        />
      ) : filtered.length === 0 ? (
        <ResourceState
          kind="no-match"
          icon={<McpCategoryIcon category={selectedCategory} className="w-6 h-6" />}
          title={t("mcpLibrary.noMatches")}
          detail={t("mcpLibrary.noMatchesHint")}
          action={
            <button type="button" className="btn-secondary" onClick={() => {
              setQ("");
              setSelectedTag(null);
            }}>{t("mcpLibrary.clearFilters")}</button>
          }
        />
      ) : (
        <div
          className="arca-asset-list arca-mcp-list"
          role="list"
          aria-label={t("centralAssets.mcpList")}
        >
          {cards}
        </div>
      )}

      </ResourceWorkspace>
      {managingSources && <McpSourcesDialog state={state} onClose={() => setManagingSources(false)} />}
      {iconPickerEntry && (
        <McpIconPickerDialog
          assetKey={keyOf(iconPickerEntry)}
          entry={iconPickerEntry}
          preference={mcpIcons.preferences[keyOf(iconPickerEntry)]}
          onSelectBuiltin={(iconId) => mcpIcons.selectBuiltin(keyOf(iconPickerEntry), iconId)}
          onUpload={() => mcpIcons.upload(keyOf(iconPickerEntry))}
          onReset={() => mcpIcons.reset(keyOf(iconPickerEntry))}
          onClose={() => setIconPickerEntry(null)}
        />
      )}
      {tagPickerEntry && (
        <McpTagPickerDialog
          assetKey={keyOf(tagPickerEntry)}
          entry={tagPickerEntry}
          iconPreference={mcpIcons.preferences[keyOf(tagPickerEntry)]}
          initialTags={resolveMcpTags(tagPickerEntry, mcpTags.tagsByKey)}
          availableTags={availableTags}
          onSave={(nextTags) => mcpTags.setTags(keyOf(tagPickerEntry), nextTags)}
          onClose={() => setTagPickerEntry(null)}
        />
      )}
      {tagManagerState.open && (
        <McpTagManagerDialog
          catalog={catalog}
          tagPreferences={mcpTags.tagsByKey}
          iconPreferences={mcpIcons.preferences}
          initialTag={tagManagerState.initialTag}
          availableTags={availableTags}
          onSaveBatch={mcpTags.setTagsBatch}
          onClose={() => setTagManagerState({ open: false, initialTag: null })}
        />
      )}
    </div>
  );
}

function RegistryCard({
  item,
  tags,
  iconPreference,
  selected,
  installedAgents,
  linkedAgents,
  sourceName,
  onOpen,
  onEditTags,
  onDelete,
}: {
  item: CatalogItem;
  tags: string[];
  iconPreference?: McpIconPreference;
  selected: boolean;
  installedAgents: string[];
  linkedAgents?: string[];
  sourceName: (id: string) => string;
  onOpen: () => void;
  onEditTags: () => void;
  onDelete?: () => void;
}) {
  const { t } = useTranslation();
  const { entry } = item;
  const ep = endpointOf(entry);
  const transport = transportOf(entry).toUpperCase();
  const discoveredAgent = entry.origin?.kind === "discovered" ? entry.origin.agent ?? installedAgents[0] : undefined;
  const source = discoveredAgent
    ? agentName(discoveredAgent)
    : originLabel(entry.origin, sourceName);

  return (
    <>
      <button
        type="button"
        className="arca-asset-list-row arca-mcp-list-row"
        data-selected={selected ? "true" : undefined}
        data-attention={item.in_effect ? undefined : "shadowed"}
        aria-label={`${t("centralAssets.openMcpDetails", { name: entry.name })} · ${transport} · ${source}`}
        aria-pressed={selected}
        onClick={onOpen}
      >
        <span className="arca-mcp-card-top">
          <span className="arca-asset-list-identity">
            <McpAvatar assetKey={keyOf(entry)} entry={entry} preference={iconPreference} size={34} />
            <span className="arca-asset-list-copy">
              <span className="arca-mcp-card-title-row">
                <strong title={entry.name}>{entry.name}</strong>
                {!item.in_effect && (
                  <span className="arca-mcp-overridden-pill">{t("centralAssets.shadowed")}</span>
                )}
              </span>
              <code title={ep.text}>{ep.text}</code>
            </span>
          </span>
        </span>
        <span className="arca-mcp-card-meta">
          <span className="arca-mcp-card-meta-left">
            <span className="arca-mcp-card-transport">{transport}</span>
            <span className="arca-mcp-card-dot" aria-hidden="true">·</span>
            <span className="arca-asset-list-source" title={source}>{source}</span>
          </span>
          {tags.length > 0 && (
            <span className="arca-mcp-card-tags">
              {tags.slice(0, 2).map((tag) => (
                <span key={tag} className="arca-mcp-tag-chip" title={tag}>
                  {tag}
                </span>
              ))}
              {tags.length > 2 && (
                <span className="arca-mcp-tag-more">+{tags.length - 2}</span>
              )}
            </span>
          )}
        </span>
      </button>
      {linkedAgents && <LinkedAgents ids={linkedAgents}/>}
      <div className="arca-model-card-actions arca-mcp-card-actions" data-count={onDelete ? "2" : "1"}>
        <button
          type="button"
          className="arca-model-card-action arca-mcp-card-tag-btn"
          aria-label={t("mcpTags.editFor", { name: entry.name })}
          title={t("mcpTags.editFor", { name: entry.name })}
          onClick={(event) => {
            event.stopPropagation();
            onEditTags();
          }}
        >
          <TagIcon className="w-3.5 h-3.5" />
        </button>
        {onDelete && (
          <button
            type="button"
            className="arca-model-card-action arca-model-card-delete"
            aria-label={`删除 ${entry.name}`}
            title={`删除 ${entry.name}`}
            onClick={(event) => {
              event.stopPropagation();
              onDelete();
            }}
          >
            <TrashIcon className="w-3.5 h-3.5" />
          </button>
        )}
      </div>
    </>
  );
}

function RegistryDetail({
  entry,
  inEffect,
  tags,
  availableTags,
  tagsSaving,
  iconPreference,
  overriddenBy,
  onOpenEffective,
  installedAgents,
  linkedAgents,
  sourceName,
  onClose,
  onCustomizeIcon,
  onSaveTags,
  onEdit,
  onDelete,
}: {
  entry: RegistryEntry;
  inEffect: boolean;
  tags: string[];
  availableTags: string[];
  tagsSaving?: boolean;
  iconPreference?: McpIconPreference;
  overriddenBy?: string;
  onOpenEffective?: () => void;
  installedAgents: string[];
  linkedAgents?: string[];
  sourceName: (id: string) => string;
  onClose: () => void;
  onCustomizeIcon: () => void;
  onSaveTags: (nextTags: string[]) => Promise<void>;
  onEdit?: () => void;
  onDelete?: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const [addingTag, setAddingTag] = useState(false);
  const [tagDraft, setTagDraft] = useState("");
  const [copiedEp, setCopiedEp] = useState(false);
  const [copiedJson, setCopiedJson] = useState(false);
  const tagInputRef = useRef<HTMLInputElement>(null);

  const assetKey = keyOf(entry);
  const endpoint = endpointOf(entry);
  const transport = transportOf(entry).toUpperCase();
  const isHttp = transportOf(entry) === "http";
  const discoveredAgent = entry.origin?.kind === "discovered" ? entry.origin.agent ?? installedAgents[0] : undefined;
  const source = discoveredAgent
    ? agentName(discoveredAgent)
    : originLabel(entry.origin, sourceName);
  const configValue = useMemo(() => displayMcpConfig(entry), [entry]);
  const configText = useMemo(() => JSON.stringify(configValue, null, 2), [configValue]);
  const highlightedJson = useMemo(() => renderHighlightedJson(configValue), [configValue]);

  useEffect(() => {
    setAddingTag(false);
    setTagDraft("");
    setCopiedEp(false);
    setCopiedJson(false);
  }, [assetKey, inEffect]);

  useEffect(() => {
    if (addingTag) {
      requestAnimationFrame(() => tagInputRef.current?.focus());
    }
  }, [addingTag]);

  const unusedSuggestions = useMemo(() => {
    const existing = new Set(tags.map((item) => item.trim().toLowerCase()));
    return availableTags.filter((candidate) => !existing.has(candidate.trim().toLowerCase())).slice(0, 6);
  }, [availableTags, tags]);

  const commitTag = async (raw: string, keepOpen = false) => {
    if (tagsSaving) return;
    const { next, added, error } = appendMcpTag(tags, raw);
    if (error) {
      toast.show({
        kind: "warning",
        msg: t("mcpTags.limitHint", { maxLen: MAX_MCP_TAG_LEN, maxCount: MAX_MCP_TAGS_PER_ASSET }),
      });
      return;
    }
    setTagDraft("");
    if (!keepOpen) setAddingTag(false);
    if (added && (next.length !== tags.length || next.some((v, idx) => v !== tags[idx]))) {
      await onSaveTags(next);
    }
  };

  const removeTag = async (target: string) => {
    if (tagsSaving) return;
    const folded = target.trim().toLowerCase();
    await onSaveTags(tags.filter((item) => item.trim().toLowerCase() !== folded));
  };

  const copyEndpoint = () => {
    void navigator.clipboard.writeText(endpoint.text)
      .then(() => {
        setCopiedEp(true);
        toast.show({ kind: "success", msg: t("mcpDetail.endpointCopied") });
        window.setTimeout(() => setCopiedEp(false), 1300);
      })
      .catch(() => toast.show({ kind: "error", msg: t("notifications.copyFailed") }));
  };

  const copyJson = () => {
    void navigator.clipboard.writeText(configText)
      .then(() => {
        setCopiedJson(true);
        toast.show({ kind: "success", msg: t("mcpDetail.jsonCopied") });
        window.setTimeout(() => setCopiedJson(false), 1300);
      })
      .catch(() => toast.show({ kind: "error", msg: t("notifications.copyFailed") }));
  };

  const avatar = (
    <button
      type="button"
      className="arca-mcp-detail-avatar"
      onClick={onCustomizeIcon}
      title={t("mcpDetail.changeIcon")}
      aria-label={t("mcpDetail.changeIcon")}
    >
      <McpAvatar assetKey={assetKey} entry={entry} preference={iconPreference} size={42} />
      <span className="arca-mcp-detail-avatar-overlay" aria-hidden="true">
        <EditIcon className="w-3.5 h-3.5" />
      </span>
    </button>
  );

  const subtitle = (
    <div className="arca-mcp-detail-meta">
      {!inEffect && (
        <span className="arca-mcp-overridden-pill">{t("centralAssets.shadowed")}</span>
      )}
      <span className="arca-mcp-detail-transport">{transport}</span>
      <span className="arca-mcp-detail-dot" aria-hidden="true">·</span>
      <span className="arca-mcp-detail-source">{source}</span>
      {entry.source_url && (
        <>
          <span className="arca-mcp-detail-dot" aria-hidden="true">·</span>
          <button
            type="button"
            className="arca-mcp-detail-meta-link"
            title={entry.source_url}
            onClick={() => void openUrl(entry.source_url!)}
          >
            <span>{t("mcpDetail.docs")}</span>
            <ExternalLinkIcon className="w-3 h-3" />
          </button>
        </>
      )}
      {entry.repo && entry.repo !== entry.source_url && (
        <>
          <span className="arca-mcp-detail-dot" aria-hidden="true">·</span>
          <button
            type="button"
            className="arca-mcp-detail-meta-link"
            title={entry.repo}
            onClick={() => void openUrl(entry.repo!)}
          >
            <span>{repoLinkLabel(entry.repo, t("mcpDetail.homepage"))}</span>
            <ExternalLinkIcon className="w-3 h-3" />
          </button>
        </>
      )}
    </div>
  );

  return (
    <DialogFrame
      kind="detail"
      className="arca-mcp-detail-dialog"
      title={entry.name}
      subtitle={subtitle}
      leading={avatar}
      label={t("desktop.resourceWorkspace.details", { value0: entry.name })}
      closeLabel={t("desktop.resourceWorkspace.closeDetails")}
      onClose={onClose}
      footerStart={onDelete ? (
        <button
          type="button"
          onClick={onDelete}
          className="arca-mcp-detail-delete"
          title={t("mcpDetail.deleteAsset")}
        >
          <TrashIcon className="w-3.5 h-3.5" />
          <span>{t("common.delete")}</span>
        </button>
      ) : undefined}
      footerEnd={onEdit ? (
        <button type="button" onClick={onEdit} className="btn-primary arca-mcp-detail-edit">
          <EditIcon className="w-3.5 h-3.5" />
          <span>{t("mcpDetail.editConfig")}</span>
        </button>
      ) : undefined}
    >
      <div className="arca-mcp-detail-body">
        {!overriddenBy && <LinkedAgents ids={linkedAgents} detail/>}
        {overriddenBy && (
          <div className="arca-mcp-detail-overridden" role="status">
            <span className="arca-mcp-detail-overridden-copy">
              <span className="arca-mcp-detail-overridden-dot" aria-hidden="true" />
              <span>{t("mcpDetail.overriddenBanner", { source: overriddenBy })}</span>
            </span>
            {onOpenEffective && (
              <button
                type="button"
                className="arca-mcp-detail-jump"
                onClick={onOpenEffective}
              >
                {t("mcpDetail.viewEffective")} →
              </button>
            )}
          </div>
        )}

        {entry.description && (
          <p className="arca-mcp-detail-desc">{entry.description}</p>
        )}

        <div className="arca-mcp-detail-tags-wrap" aria-label={t("mcpTags.label")}>
          <div className="arca-mcp-detail-tags">
            {tags.map((tag) => (
              <span key={tag} className="arca-mcp-detail-tag">
                <span>{tag}</span>
                <button
                  type="button"
                  className="arca-mcp-detail-tag-rm"
                  disabled={tagsSaving}
                  aria-label={t("mcpTags.removeTag", { tag })}
                  title={t("mcpTags.removeTag", { tag })}
                  onClick={() => void removeTag(tag)}
                >
                  <XIcon className="w-2.5 h-2.5" />
                </button>
              </span>
            ))}
            {addingTag ? (
              <ImeInput
                ref={tagInputRef}
                type="text"
                className="arca-mcp-detail-tag-input"
                value={tagDraft}
                disabled={tagsSaving}
                placeholder={t("mcpDetail.addTagPlaceholder")}
                aria-label={t("mcpTags.addPlaceholder")}
                onChange={(event) => setTagDraft(event.currentTarget.value)}
                onKeyDown={(event) => {
                  if (isImeKey(event.nativeEvent)) return;
                  if (event.key === "Escape") {
                    event.preventDefault();
                    event.stopPropagation();
                    setTagDraft("");
                    setAddingTag(false);
                  } else if (event.key === "Enter") {
                    event.preventDefault();
                    if (tagDraft.trim()) void commitTag(tagDraft);
                    else setAddingTag(false);
                  }
                }}
                onBlur={() => {
                  if (tagDraft.trim()) void commitTag(tagDraft);
                  else setAddingTag(false);
                }}
              />
            ) : tags.length < MAX_MCP_TAGS_PER_ASSET ? (
              <button
                type="button"
                className="arca-mcp-detail-tag-add"
                disabled={tagsSaving}
                onClick={() => setAddingTag(true)}
              >
                <PlusIcon className="w-3 h-3" />
                <span>{t("mcpDetail.addTagChip")}</span>
              </button>
            ) : null}
          </div>

          {addingTag && unusedSuggestions.length > 0 && (
            <div className="arca-mcp-detail-tag-suggestions">
              <span>{t("mcpDetail.commonTags")}</span>
              {unusedSuggestions.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  className="arca-mcp-detail-tag-suggest"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => {
                    void commitTag(tag, true);
                    tagInputRef.current?.focus();
                  }}
                >
                  + {tag}
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="arca-mcp-tech-panel">
          <button
            type="button"
            className="arca-mcp-tech-endpoint"
            title={t("mcpDetail.copyEndpoint")}
            aria-label={t("mcpDetail.copyEndpoint")}
            onClick={copyEndpoint}
          >
            <span className="arca-mcp-tech-endpoint-main">
              <span className="arca-mcp-tech-endpoint-icon" aria-hidden="true">
                {isHttp ? <LanguageIcon className="w-3.5 h-3.5" /> : <TerminalIcon className="w-3.5 h-3.5" />}
              </span>
              <code title={endpoint.text}>{endpoint.text}</code>
            </span>
            <span className="arca-mcp-tech-endpoint-copy" data-copied={copiedEp || undefined}>
              {copiedEp ? (
                <>
                  <CheckIcon className="w-3.5 h-3.5" />
                  <span>{t("notifications.copied")}</span>
                </>
              ) : (
                <CopyIcon className="w-3.5 h-3.5" />
              )}
            </span>
          </button>

          <div className="arca-mcp-tech-code-wrap">
            <button
              type="button"
              className="arca-mcp-tech-code-copy"
              data-copied={copiedJson || undefined}
              title={t("mcpDetail.copyJson")}
              aria-label={t("mcpDetail.copyJson")}
              onClick={copyJson}
            >
              {copiedJson ? (
                <>
                  <CheckIcon className="w-3 h-3" />
                  <span>{t("notifications.copied")}</span>
                </>
              ) : (
                <>
                  <CopyIcon className="w-3 h-3" />
                  <span>JSON</span>
                </>
              )}
            </button>
            <pre className="arca-mcp-tech-pre">{highlightedJson}</pre>
          </div>
        </div>
      </div>
    </DialogFrame>
  );
}
