import { LinkedAgents, useLibraryItems } from "./Library";
import { linkedAgentIndex } from "../lib/consumption";
import { ResourceIcon } from "./resourcePresentation";
import protocolDefinitions from "../../../../packages/data/model-protocols.json";
import { memo, useCallback, useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useModelObservationRevision } from "../lib/modelObservation";
import { cachedModelLibrary, loadModelLibrary } from "../lib/modelLibrary";
import { useTranslation } from "react-i18next";
import { openUrl } from "@tauri-apps/plugin-opener";
import {
  copyToClipboard,
  exportModelCurl,
  listCredentialStores,
  revealModelProviderCredential,
} from "../lib/api";
import type { ConsumptionState } from "../hooks/useConsumptionState";
import type {
  CentralAssetDraft,
  CredentialStoreConfig,
  ModelProfile,
  ModelProfileView,
  ModelProviderConfig,
  ModelProviderInstanceView,
  ModelProviderView,
  ModelProtocol,
  ProviderModelSummary,
  ResourceNavigationIntent,
} from "../lib/types";
import { formatError, formatErrorDetails } from "../lib/format";
import { requiresAgentReview } from "../lib/agentOperation";
import { ProviderModelCatalogDialog } from "./ProviderModelCatalog";
import {
  getCachedModelsDevMetadata,
  loadModelsDevMetadata,
  type ModelsDevMetadata,
} from "../lib/modelsDev";
import { Avatar, Badge } from "./ui";
import { ResourceState } from "./ResourceState";
import { DialogShell } from "./DialogShell";
import { ImeInput, isImeKey } from "./ImeInput";
import { AssetOperationReviewDialog } from "./AssetOperationReviewDialog";
import { CredentialStoresDialog } from "./CredentialStoresDialog";
import { FormSelect } from "./FormSelect";
import { ProviderGlyph, providerIconUrl } from "./providerIcons";
import geminiProtocolIconUrl from "../assets/agents/gemini.svg";
import {
  ArrowLeftIcon,
  CalendarIcon,
  CheckIcon,
  ChevronDownIcon,
  CopyIcon,
  EditIcon,
  ExternalLinkIcon,
  EyeIcon,
  EyeOffIcon,
  GaugeIcon,
  KeyIcon,
  KeyRoundIcon,
  LayersIcon,
  LinkIcon,
  MoreHorizontalIcon,
  NetworkIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  SparklesIcon,
  TerminalIcon,
  TrashIcon,
  XIcon,
} from "./icons";
import { ToastNotice, useToast } from "./Toast";
import {
  InspectorField,
  InspectorMetric,
  InspectorMetrics,
  ResourceInspector,
  ResourceWorkspace,
  SidebarItem,
  SidebarSection,
  WorkspaceSidebar,
} from "./ResourceWorkspace";

const PROTOCOLS = protocolDefinitions as Array<{ id: ModelProtocol; label: string; endpoint_path: string }>;
const DEFAULT_ENDPOINT_PATHS = Object.fromEntries(
  PROTOCOLS.map(({ id, endpoint_path }) => [id, endpoint_path]),
) as Record<ModelProtocol, string>;

const KEYCHAIN_STORE_ID = "keychain";
const ARCA_WEB_URL = "https://arca-web-delta.vercel.app/";

const emptyProfile = (): ModelProfile => ({
  provider_id: "",
  id: "",
  name: "",
  provider: "",
  protocol: "openai-responses",
  base_url: "",
  model: "",
});

function protocolLabel(protocol: ModelProtocol) {
  return PROTOCOLS.find((item) => item.id === protocol)?.label ?? protocol;
}

function defaultProtocol(
  protocols: ModelProviderConfig["protocols"] | undefined,
  preferred?: ModelProtocol,
): ModelProtocol {
  return preferred && protocols?.[preferred] ? preferred
    : PROTOCOLS.find(({ id }) => protocols?.[id])?.id ?? "openai-responses";
}

function providerLabel(providers: ModelProviderView[], provider: string) {
  return providers.find((item) => item.id === provider)?.name ?? (provider || "Custom Provider");
}

function isCustomProviderInstance(
  instance: ModelProviderInstanceView,
  templates: ModelProviderView[],
) {
  return instance.provider === "custom"
    || templates.find((template) => template.id === instance.provider)?.category === "custom";
}

function partitionProviderInstances(
  instances: ModelProviderInstanceView[],
  templates: ModelProviderView[],
) {
  const builtin: ModelProviderInstanceView[] = [];
  const custom: ModelProviderInstanceView[] = [];
  for (const instance of instances) {
    (isCustomProviderInstance(instance, templates) ? custom : builtin).push(instance);
  }
  return { builtin, custom };
}

const SIDEBAR_PROVIDER_PREVIEW = 5;

function previewProviderInstances(
  items: ModelProviderInstanceView[],
  expanded: boolean,
  selectedId: string | null,
) {
  if (expanded || items.length <= SIDEBAR_PROVIDER_PREVIEW) return items;
  const preview = items.slice(0, SIDEBAR_PROVIDER_PREVIEW);
  const selected = selectedId ? items.find((item) => item.id === selectedId) : undefined;
  if (selected && !preview.some((item) => item.id === selected.id)) {
    return [...preview, selected];
  }
  return preview;
}

function ProviderSidebarGroup({
  title,
  items,
  selectedId,
  onSelect,
}: {
  title: string;
  items: ModelProviderInstanceView[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const visible = previewProviderInstances(items, expanded, selectedId);
  if (items.length === 0) return null;
  const hiddenCount = Math.max(0, items.length - SIDEBAR_PROVIDER_PREVIEW);

  return (
    <SidebarSection title={title}>
      {visible.map((provider) => (
        <SidebarItem
          key={provider.id}
          active={selectedId === provider.id}
          icon={<ProviderGlyph id={provider.provider} name={provider.name} size={18} />}
          label={provider.name}
          count={provider.model_count}
          onClick={() => onSelect(provider.id)}
        />
      ))}
      {hiddenCount > 0 && (
        <button
          type="button"
          className="arca-sidebar-more"
          aria-expanded={expanded}
          onClick={() => setExpanded((value) => !value)}
        >
          <ChevronDownIcon className="arca-sidebar-more-icon" />
          {expanded
            ? t("models.showLessProviders")
            : t("models.showMoreProviders", { count: hiddenCount })}
        </button>
      )}
    </SidebarSection>
  );
}

function providerTemplateConnection(provider: ModelProviderView | null | undefined) {
  return {
    base_url: provider?.base_url ?? "",
    protocols: provider
      ? Object.fromEntries(
          Object.entries(provider.protocols)
            .map(([protocol, config]) => [protocol, { ...config! }]),
        ) as ModelProviderConfig["protocols"]
      : {},
  };
}

function providerTemplatePath(
  provider: ModelProviderView | null | undefined,
  protocol: ModelProtocol,
  configuredBase?: string,
) {
  const path = provider?.protocols[protocol]?.endpoint_path ?? DEFAULT_ENDPOINT_PATHS[protocol];
  const base = configuredBase && normalizeBaseUrl(configuredBase);
  const templateRequest = provider?.base_url && fullRequestUrl(provider.base_url, path);
  return base && templateRequest && templateRequest.startsWith(`${base}/`)
    ? templateRequest.slice(base.length)
    : path;
}

function normalizeBaseUrl(value: string) {
  const normalized = value.trim().replace(/\/+$/, "");
  if (!normalized || /[\s<>{}]/.test(normalized) || /%(?:3c|3e|7b|7d)/i.test(normalized)) return null;
  try {
    const url = new URL(normalized);
    if (
      !["http:", "https:"].includes(url.protocol)
      || !url.hostname
      || url.username
      || url.password
      || url.search
      || url.hash
    ) return null;
    return normalized;
  } catch {
    return null;
  }
}

function normalizeModelCatalogUrl(value: string) {
  const normalized = value.trim();
  if (!normalized || /\s/.test(normalized)) return null;
  try {
    const url = new URL(normalized);
    if (
      !["http:", "https:"].includes(url.protocol)
      || !url.hostname
      || url.username
      || url.password
      || url.hash
    ) return null;
    return normalized;
  } catch {
    return null;
  }
}

function normalizeProviderPortalUrl(value: string) {
  const normalized = value.trim();
  if (!normalized || /\s/.test(normalized)) return null;
  try {
    const url = new URL(normalized);
    if (url.protocol !== "https:" || !url.hostname || url.username || url.password || url.hash) return null;
    if ([...url.searchParams.keys()].some((name) =>
      /^(key|api_key|apikey|token|access_token|secret|password|authorization|credential|sig|signature)$/i.test(name))) return null;
    return normalized;
  } catch {
    return null;
  }
}

// Decode only for presentation. The editable and persisted URL remains the
// original string: decoded '&', '#', or '=' may belong inside a query value.
function readablePortalUrl(value: string) {
  const decode = (part: string) => {
    try {
      return decodeURIComponent(part).replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, encodeURIComponent);
    } catch { return part; }
  };
  const queryStart = value.indexOf("?");
  if (queryStart < 0) return decode(value);
  const query = value.slice(queryStart + 1).split("&").map((parameter) => {
    const separator = parameter.indexOf("=");
    const decodeQuery = (part: string) => decode(part.replace(/\+/g, " "));
    return separator < 0
      ? decodeQuery(parameter)
      : `${decodeQuery(parameter.slice(0, separator))}=${decodeQuery(parameter.slice(separator + 1))}`;
  }).join("&");
  return `${decode(value.slice(0, queryStart))}?${query}`;
}

function normalizeEndpointPath(value: string) {
  const trimmed = value.trim();
  if (
    !trimmed
    || /\s/.test(trimmed)
    || trimmed.includes("#")
    || trimmed.includes("?")
    || trimmed.includes("://")
    || trimmed.startsWith("//")
    || trimmed.includes("\\")
  ) return null;
  const normalized = `/${trimmed.replace(/^\/+/, "")}`;
  if (normalized.split("/").some((segment) => {
    const lower = segment.toLocaleLowerCase();
    const decodedDots = lower.replaceAll("%2e", ".");
    return decodedDots === "." || decodedDots === ".."
      || lower.includes("%2f") || lower.includes("%5c");
  })) {
    return null;
  }
  const first = normalized.replace(/^\/+/, "").split("/", 1)[0];
  if (!trimmed.startsWith("/") && (first.includes(".") || first.includes(":"))) return null;
  return normalized;
}

function fullRequestUrl(baseUrl: string, endpointPath: string) {
  const base = normalizeBaseUrl(baseUrl);
  const path = normalizeEndpointPath(endpointPath);
  return base && path ? `${base}${path}` : "";
}

function profileProviderName(
  profile: ModelProfileView,
  instances: ModelProviderInstanceView[],
  providers: ModelProviderView[],
) {
  return instances.find((item) => item.id === profile.provider_id)?.name
    ?? providerLabel(providers, profile.provider);
}

function formatTokens(value: number) {
  if (value >= 1_000_000) {
    return `${Number((value / 1_000_000).toFixed(value % 1_000_000 === 0 ? 0 : 2))}M`;
  }
  if (value >= 1_000) {
    return `${Number((value / 1_000).toFixed(value % 1_000 === 0 ? 0 : 1))}K`;
  }
  return String(value);
}

function formatCatalogCost(value: number) {
  return `$${Number(value.toFixed(value < 0.01 ? 4 : 2))}/M`;
}

function readableModelName(
  profile: ModelProfileView,
  providerName: string,
  metadata?: ModelsDevMetadata,
) {
  const profileName = profile.name.trim();
  const isProviderPlaceholder = [providerName, profile.provider]
    .some((candidate) => candidate.trim().toLocaleLowerCase() === profileName.toLocaleLowerCase());
  return ((!profileName || isProviderPlaceholder ? metadata?.name : profileName) || profileName || profile.model);
}

const modelLinkKey = (profile: ModelProfileView) => profile.id;

export function ModelsView({
  consumptionState,
  intent,
  onIntentConsumed,
}: {
  consumptionState?: ConsumptionState;
  intent?: Extract<ResourceNavigationIntent, { domain: "model" }>;
  onIntentConsumed?(id: number): void;
} = {}) {
  const initialLibrary = cachedModelLibrary();
  const [profiles, setProfiles] = useState<ModelProfileView[]>(initialLibrary?.profiles ?? []);
  const [providers, setProviders] = useState<ModelProviderView[]>(initialLibrary?.providers ?? []);
  const [providerInstances, setProviderInstances] = useState<ModelProviderInstanceView[]>(initialLibrary?.instances ?? []);
  const [providerFilter, setProviderFilter] = useState<string | null>(null);
  const [providerCatalogOpen, setProviderCatalogOpen] = useState(false);
  const [modelCatalogOpen, setModelCatalogOpen] = useState(false);
  const [manualModelPrefill, setManualModelPrefill] = useState("");
  const [manualCameFromCatalog, setManualCameFromCatalog] = useState(false);
  const [credentialStores, setCredentialStores] = useState<CredentialStoreConfig[]>([]);
  const [credentialStoresOpen, setCredentialStoresOpen] = useState(false);
  const [creatingForProviderId, setCreatingForProviderId] = useState<string | null>(null);
  const [creatingProviderTemplate, setCreatingProviderTemplate] = useState<ModelProviderView | null>(null);
  const [editingProvider, setEditingProvider] = useState<ModelProviderInstanceView | null | undefined>(undefined);
  const [selectedProfileId, setSelectedProfileId] = useState<string | null>(null);
  const [editing, setEditing] = useState<ModelProfileView | null | undefined>(undefined);
  const [loading, setLoading] = useState(!initialLibrary);
  const [readError, setReadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [addingCatalogId, setAddingCatalogId] = useState<string | null>(null);
  const catalogAddPending = useRef(false);
  const deferredQuery = useDeferredValue(query);
  const [modelsDevByProfileId, setModelsDevByProfileId] = useState<Record<string, ModelsDevMetadata>>({});
  const toast = useToast();
  const { t } = useTranslation();
  const lastConsumedIntentId = useRef<number | null>(null);

  const modelRevision = useModelObservationRevision();
  const storeQueryGeneration = useRef(0);
  const refreshCredentialStores = useCallback(async () => {
    const generation = ++storeQueryGeneration.current;
    const stores = await listCredentialStores();
    if (generation === storeQueryGeneration.current) setCredentialStores(stores);
  }, []);
  useEffect(() => {
    void refreshCredentialStores().catch(() => {});
    return () => { storeQueryGeneration.current += 1; };
  }, [refreshCredentialStores, modelRevision]);

  const queryGeneration = useRef(0);
  const refresh = useCallback(async (force = false) => {
    const generation = ++queryGeneration.current;
    const { profiles: nextProfiles, providers: nextProviders, instances: nextProviderInstances } = await loadModelLibrary(force);
    if (generation !== queryGeneration.current) return;
    setProfiles(nextProfiles);
    setProviders(nextProviders);
    setProviderInstances(nextProviderInstances);
    setProviderFilter((current) =>
      current && nextProviderInstances.some((provider) => provider.id === current) ? current : null
    );
    setSelectedProfileId((current) =>
      current && nextProfiles.some((profile) => profile.id === current) ? current : null
    );
  }, []);

  useEffect(() => {
    let active = true;
    refresh()
      .then(() => { if (active) setReadError(null); })
      .catch((error) => {
        if (active) setReadError(formatErrorDetails(error));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; queryGeneration.current += 1; };
  }, [refresh, modelRevision]);

  useEffect(() => {
    let active = true;
    setModelsDevByProfileId(getCachedModelsDevMetadata(profiles));
    if (profiles.length > 0) {
      void loadModelsDevMetadata(profiles).then((metadata) => {
        if (active) setModelsDevByProfileId(metadata);
      });
    }
    return () => { active = false; };
  }, [profiles]);

  const searchIndex = useMemo(() => {
    const instanceNames = new Map(providerInstances.map((item) => [item.id, item.name]));
    const templateNames = new Map(providers.map((item) => [item.id, item.name]));
    return profiles.map((profile) => ({ profile, text: [
        profile.name,
        profile.id,
        profile.model,
        profile.base_url,
        profile.provider,
        instanceNames.get(profile.provider_id ?? "") ?? templateNames.get(profile.provider) ?? profile.provider,
        profile.catalog_key,
        protocolLabel(profile.protocol),
      ]
        .join(" ")
        .toLocaleLowerCase() }));
  }, [profiles, providerInstances, providers]);
  const visibleProfiles = useMemo(() => {
    const needle = deferredQuery.trim().toLocaleLowerCase();
    return searchIndex.filter(({ profile, text }) =>
      (!providerFilter || profile.provider_id === providerFilter) && (!needle || text.includes(needle)),
    ).map(({ profile }) => profile);
  }, [searchIndex, providerFilter, deferredQuery]);

  const linked = useMemo(() => linkedAgentIndex(consumptionState?.inventory ?? null, "model"), [consumptionState?.inventory]);
  const connections = useLibraryItems(visibleProfiles, linked, modelLinkKey);
  const filteredProfiles = connections?.items ?? visibleProfiles;
  const refreshAfterSave = () => {
    void refresh(true).catch((error) => {
      setReadError(formatErrorDetails(error));
    });
  };
  const saveDraft = async (draft: CentralAssetDraft) => {
    if (!consumptionState) throw new Error(t("models.saveUnavailable"));
    const plan = await consumptionState.planUpdate(draft, { reviewOnlyWhenNeeded: true });
    if (requiresAgentReview(plan)) return false;
    await consumptionState.commit({ background: true });
    toast.show({ kind: "success", msg: t("models.saved") });
    await refresh(true).catch((error) => setReadError(formatErrorDetails(error)));
    return true;
  };

  const selectedProfile = profiles.find((profile) => profile.id === selectedProfileId) ?? null;
  const selectedProvider = providerInstances.find((provider) => provider.id === providerFilter) ?? null;
  const creationDisabled = !consumptionState || consumptionState.committing || Boolean(consumptionState.plan) || addingCatalogId !== null;
  const selectedProviderProtocols = selectedProvider
    ? PROTOCOLS.filter(({ id }) => selectedProvider.protocols[id]).map(({ id, label }) => ({ id, label }))
    : [];
  const selectedProviderDefaultProtocol: ModelProtocol = selectedProvider
    ? defaultProtocol(
        selectedProvider.protocols,
        providers.find((template) => template.id === selectedProvider.provider)?.default_protocol,
      )
    : PROTOCOLS[0].id;
  const { builtin: builtinProviders, custom: customProviders } = useMemo(
    () => partitionProviderInstances(providerInstances, providers),
    [providerInstances, providers],
  );

  useEffect(() => {
    if (!intent || loading || lastConsumedIntentId.current === intent.id) return;
    lastConsumedIntentId.current = intent.id;
    if (intent.kind === "create") {
      setSelectedProfileId(null);
      setProviderCatalogOpen(true);
      onIntentConsumed?.(intent.id);
      return;
    }
    const profile = profiles.find((candidate) => candidate.id === intent.profileId);
    setQuery("");
    setProviderFilter(null);
    setSelectedProfileId(profile?.id ?? null);
    if (!profile) toast.show({ kind: "error", msg: t("models.notFound", { id: intent.profileId }) });
    onIntentConsumed?.(intent.id);
  }, [intent, loading, onIntentConsumed, profiles, t, toast]);

  const clearSelection = useCallback(() => {
    setSelectedProfileId(null);
    setEditing(undefined);
    setCreatingForProviderId(null);
    setCreatingProviderTemplate(null);
    setModelCatalogOpen(false);
    setManualModelPrefill("");
    setManualCameFromCatalog(false);
  }, []);
  const selectProvider = (id: string | null) => {
    clearSelection();
    setProviderFilter(id);
  };
  const planProfileDelete = useCallback(async (profile: ModelProfileView) => {
    if (!consumptionState) return;
    try {
      await consumptionState.planDelete({ domain: "model", profile_id: profile.id });
    } catch (error) {
      toast.show({ kind: "error", msg: t("models.cannotDelete", { error: formatError(error) }) });
    }
  }, [consumptionState?.planDelete, toast.show, t]);
  const openAddModel = () => {
    if (!selectedProvider || creationDisabled) return;
    clearSelection();
    if (selectedProvider.model_discovery_supported) {
      setModelCatalogOpen(true);
      return;
    }
    setManualModelPrefill("");
    setManualCameFromCatalog(false);
    setCreatingForProviderId(selectedProvider.id);
    setEditing(null);
  };
  const openManualModelFromCatalog = (prefill?: string) => {
    if (!selectedProvider || creationDisabled) return;
    setModelCatalogOpen(false);
    setManualModelPrefill(prefill ?? "");
    setManualCameFromCatalog(true);
    setCreatingForProviderId(selectedProvider.id);
    setEditing(null);
  };
  const addCatalogModel = async (model: ProviderModelSummary, protocol: ModelProtocol) => {
    if (!selectedProvider || creationDisabled || catalogAddPending.current) return false;
    catalogAddPending.current = true;
    setAddingCatalogId(model.id);
    try {
      return await saveDraft({
        domain: "model",
        profile: {
          ...emptyProfile(),
          name: model.name || "",
          provider_id: selectedProvider.id,
          provider: selectedProvider.provider,
          model: model.id,
          protocol,
          base_url: selectedProvider.base_url,
          ...(model.context_length != null && model.context_length > 0
            ? { context_window: model.context_length } : {}),
        },
      });
    } finally {
      catalogAddPending.current = false;
      setAddingCatalogId(null);
    }
  };

  return (
    <div className="arca-models-workspace">
      <ResourceWorkspace connections={connections}
        overview={selectedProvider ? (
          <ProviderOverview
            provider={selectedProvider}
            portal={selectedProvider.portal}
            credentialStores={credentialStores}
            onEdit={consumptionState ? () => setEditingProvider(selectedProvider) : undefined}
            onDelete={consumptionState ? async () => {
              try {
                await consumptionState.planDelete({
                  domain: "model-provider",
                  provider_id: selectedProvider.id,
                });
              } catch (error) {
                toast.show({
                  kind: "error",
                  msg: t("models.cannotDeleteProvider", { error: formatError(error) }),
                });
              }
            } : undefined}
          />
        ) : undefined}
        sidebar={
          <WorkspaceSidebar title={t("models.title")} count={profiles.length}
            actions={
              <button className="btn-primary" type="button" disabled={creationDisabled} onClick={() => {
                clearSelection();
                setProviderCatalogOpen(true);
              }}>
                <PlusIcon className="w-4 h-4" />
                <span>{t("models.addProvider")}</span>
              </button>
            }
            footer={
              <>
                <button className="btn-secondary" type="button" onClick={() => setCredentialStoresOpen(true)}>
                  <KeyIcon className="w-4 h-4" />
                  <span>{t("credentialStores.title")}</span>
                </button>
                <button className="btn-secondary mt-1.5" type="button" onClick={() => {
                  void openUrl(ARCA_WEB_URL).catch((error) => toast.show({
                    kind: "error",
                    msg: t("models.openArcaWebFailed", { error: formatError(error) }),
                  }));
                }}>
                  <ExternalLinkIcon className="w-4 h-4" />
                  <span>{t("models.openArcaWeb")}</span>
                </button>
              </>
            }
          >
            <SidebarSection title={t("models.library")}>
              <SidebarItem
                active={providerFilter === null}
                icon={<ResourceIcon domain="model" className="w-3.5 h-3.5" />}
                label={t("models.allModels")}
                count={profiles.length}
                onClick={() => selectProvider(null)}
              />
            </SidebarSection>
            <ProviderSidebarGroup
              title={t("models.customProviders")}
              items={customProviders}
              selectedId={providerFilter}
              onSelect={selectProvider}
            />
            <ProviderSidebarGroup
              title={t("models.builtinProviders")}
              items={builtinProviders}
              selectedId={providerFilter}
              onSelect={selectProvider}
            />
          </WorkspaceSidebar>
        }
        query={query}
        onQueryChange={(value) => { clearSelection(); setQuery(value); }}
        searchPlaceholder={selectedProvider ? t("models.searchProviderModels") : t("models.search")}
        listLabel="Models"
        resultCount={filteredProfiles.length}
        toolbarActions={selectedProvider ? (
          <button
            type="button"
            className="btn-primary arca-add-model-trigger"
            disabled={creationDisabled}
            onClick={openAddModel}
          >
            <PlusIcon className="w-3.5 h-3.5" />
            <span>{t("models.addModelAction")}</span>
          </button>
        ) : undefined}
        inspector={selectedProfile && editing?.id === selectedProfile.id ? (
          <ModelProfileDialog
            initial={editing}
            providerInstances={providerInstances}
            providerTemplates={providers}
            preferredProviderId={editing.provider_id}
            presentation="inspector"
            onClose={clearSelection}
            onReview={async (profile) => {
              if (!consumptionState) throw new Error(t("models.saveUnavailable"));
              await saveDraft({
                domain: "model",
                existing_id: editing.id,
                profile,
              });
              clearSelection();
            }}
          />
        ) : selectedProfile ? (
          <ModelInspector
            agentIds={linked?.get(selectedProfile.id)}
            profile={selectedProfile}
            providerName={profileProviderName(selectedProfile, providerInstances, providers)}
            provider={providerInstances.find((provider) => provider.id === selectedProfile.provider_id) ?? null}
            metadata={modelsDevByProfileId[selectedProfile.id]}
            onClose={clearSelection}
            onEdit={consumptionState ? () => setEditing(selectedProfile) : undefined}
          />
        ) : undefined}
        onInspectorClose={clearSelection}
      >
        {consumptionState?.plan ? (
          <AssetOperationReviewDialog
            plan={consumptionState.plan}
            busy={consumptionState.committing}
            error={consumptionState.error}
            assetDisplayNames={Object.fromEntries(
              [
                ...profiles.map((profile) => [`model:${profile.id}`, profile.name] as const),
                ...providerInstances.map((provider) => [
                  `model-provider:${provider.id}`,
                  provider.name,
                ] as const),
              ],
            )}
            onCancel={consumptionState.cancel}
            onCommit={async () => {
              const kind = consumptionState.plan?.kind;
              await consumptionState.commit();
              refreshAfterSave();
              if (kind === "delete-asset") setSelectedProfileId(null);
              toast.show({
                kind: "success",
                msg: kind === "delete-asset" ? t("models.deleted") : t("models.saved"),
              });
            }}
          />
        ) : null}
        {loading ? (
          <ResourceState kind="loading" title={t("models.loading")} />
        ) : readError ? (
          <ResourceState
            kind="read-error"
            icon={<ResourceIcon domain="model" className="w-6 h-6" />}
            title={t("models.readFailedTitle")}
            detail={readError}
            action={<button className="btn-primary" type="button" onClick={() => {
              setLoading(true);
              setReadError(null);
              void refresh(true)
                .catch((error) => setReadError(formatErrorDetails(error)))
                .finally(() => setLoading(false));
            }}>{t("common.retry")}</button>}
          />
        ) : selectedProvider ? (
          filteredProfiles.length === 0 ? (
            <div className="arca-provider-models-empty">
              <p>{query.trim() ? t("models.noAddedMatches") : t("models.providerModelsEmpty")}</p>
              {!query.trim() && !creationDisabled && (
                <button
                  type="button"
                  className="btn-primary arca-add-model-trigger"
                  onClick={openAddModel}
                >
                  <PlusIcon className="w-3.5 h-3.5" />
                  <span>{t("models.addModelAction")}</span>
                </button>
              )}
            </div>
          ) : (
            <ModelList linked={linked}
              profiles={filteredProfiles}
              providerInstances={providerInstances}
              providers={providers}
              metadata={modelsDevByProfileId}
              selectedProfileId={selectedProfileId}
              hideProviderIcon
              onDelete={consumptionState && !creationDisabled ? planProfileDelete : undefined}
              onOpen={(profileId) => { setEditing(undefined); setSelectedProfileId(profileId); }}
            />
          )
        ) : filteredProfiles.length === 0 ? (
          <ResourceState
            kind={profiles.length === 0 ? "empty" : "no-match"}
            icon={<ResourceIcon domain="model" className="w-6 h-6" />}
            title={profiles.length === 0 ? t("models.empty") : t("models.noMatches")}
            detail={profiles.length === 0 ? t("models.emptyDetail") : t("models.noMatchesDetail")}
            action={profiles.length === 0 ? undefined : (
              <button className="btn-secondary" type="button" onClick={() => {
                setQuery("");
                setProviderFilter(null);
              }}>{t("models.clearFilters")}</button>
            )}
          />
        ) : (
          <ModelList linked={linked}
            profiles={filteredProfiles}
            providerInstances={providerInstances}
            providers={providers}
            metadata={modelsDevByProfileId}
            selectedProfileId={selectedProfileId}
            onDelete={consumptionState ? planProfileDelete : undefined}
            onOpen={(profileId) => {
              setEditing(undefined);
              setSelectedProfileId(profileId);
            }}
          />
        )}
      </ResourceWorkspace>

      {credentialStoresOpen && (
        <CredentialStoresDialog stores={credentialStores} onRefresh={refreshCredentialStores}
          onClose={() => setCredentialStoresOpen(false)} />
      )}

      {providerCatalogOpen && (
        <ProviderCatalogDialog
          providers={providers}
          onClose={() => setProviderCatalogOpen(false)}
          onUse={(provider) => {
            setProviderCatalogOpen(false);
            setCreatingProviderTemplate(provider);
            setEditingProvider(null);
          }}
        />
      )}

      {modelCatalogOpen && selectedProvider && (
        <ProviderModelCatalogDialog
          key={selectedProvider.id}
          provider={selectedProvider}
          revision={modelRevision}
          profiles={profiles}
          protocols={selectedProviderProtocols}
          defaultProtocolId={selectedProviderDefaultProtocol}
          disabled={creationDisabled}
          addingId={addingCatalogId}
          onAdd={addCatalogModel}
          onManualAdd={openManualModelFromCatalog}
          onClose={() => setModelCatalogOpen(false)}
        />
      )}

      {editing === null && (
        <ModelProfileDialog
          initial={editing}
          initialModelId={manualModelPrefill}
          providerInstances={providerInstances}
          providerTemplates={providers}
          preferredProviderId={creatingForProviderId}
          onBack={manualCameFromCatalog && selectedProvider ? () => {
            setEditing(undefined);
            setCreatingForProviderId(null);
            setManualModelPrefill("");
            setManualCameFromCatalog(false);
            setModelCatalogOpen(true);
          } : undefined}
          onClose={() => {
            setEditing(undefined);
            setCreatingForProviderId(null);
            setCreatingProviderTemplate(null);
            setManualModelPrefill("");
            setManualCameFromCatalog(false);
          }}
          onReview={async (profile) => {
            if (!consumptionState) throw new Error(t("models.saveUnavailable"));
            await saveDraft({
              domain: "model",
              existing_id: undefined,
              profile,
            });
            setEditing(undefined);
            setCreatingForProviderId(null);
            setCreatingProviderTemplate(null);
            setManualModelPrefill("");
            setManualCameFromCatalog(false);
          }}
        />
      )}

      {editingProvider !== undefined && (
        <ModelProviderDialog
          initial={editingProvider}
          providerTemplate={creatingProviderTemplate}
          providers={providers}
          credentialStores={credentialStores}
          onClose={() => {
            setEditingProvider(undefined);
            setCreatingProviderTemplate(null);
          }}
          onReview={async (provider, credential, storeId) => {
            if (!consumptionState) throw new Error(t("models.saveUnavailable"));
            await saveDraft({
              domain: "model-provider",
              existing_id: editingProvider?.id,
              provider,
              credential,
              ...(storeId ? { store_id: storeId } : {}),
            });
            setEditingProvider(undefined);
            setCreatingProviderTemplate(null);
          }}
        />
      )}

    </div>
  );
}

function protocolBrand(protocol: ModelProtocol): "anthropic" | "openai" | "gemini" | "bedrock" {
  if (protocol.startsWith("anthropic")) return "anthropic";
  if (protocol.startsWith("gemini")) return "gemini";
  if (protocol.startsWith("aws-bedrock")) return "bedrock";
  return "openai";
}

function ProtocolBrandMark({ protocol }: { protocol: ModelProtocol }) {
  const brand = protocolBrand(protocol);
  if (brand === "anthropic") {
    return (
      <span className="arca-provider-protocol-brand" data-brand="anthropic" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="#191919">
          <path d="M13.823 3.5h3.303l6.374 17h-3.304l-6.373-17Zm-7.23 0H9.99l6.373 17h-3.395l-1.275-3.495H4.809L3.534 20.5H.5l6.093-17Zm-.72 9.884h4.791L8.282 6.692 5.873 13.384Z" />
        </svg>
      </span>
    );
  }
  const src = brand === "gemini"
    ? geminiProtocolIconUrl
    : brand === "bedrock"
      ? providerIconUrl("amazon-bedrock")
      : providerIconUrl("openai");
  return (
    <span className="arca-provider-protocol-brand" data-brand={brand} aria-hidden="true">
      {src ? <img src={src} alt="" draggable={false} /> : null}
    </span>
  );
}

function ProviderPortalButton({
  portal,
  variant = "ghost",
}: {
  portal?: ModelProviderView["portal"];
  variant?: "ghost" | "addon";
}) {
  const { t } = useTranslation();
  const toast = useToast();
  if (!portal || !portal.url.startsWith("https://")) return null;
  const label = t(({
    "api-key": "models.getApiKey",
    console: "models.openProviderConsole",
    setup: "models.providerSetupGuide",
  } as const)[portal.kind]);
  const isAddon = variant === "addon";
  return (
    <button
      type="button"
      className={isAddon ? "arca-provider-portal-addon" : "btn-ghost shrink-0 whitespace-nowrap"}
      title={portal.url}
      aria-label={label}
      onClick={() => void openUrl(portal.url).catch((error) => {
        toast.show({ kind: "error", msg: t("models.openProviderLinkFailed", { error: formatError(error) }) });
      })}
    >
      {isAddon ? <KeyRoundIcon className="w-3.5 h-3.5 shrink-0" /> : <ExternalLinkIcon className="w-4 h-4" />}
      <span>{label}</span>
    </button>
  );
}

function ProviderOverview({
  provider,
  portal,
  credentialStores,
  onEdit,
  onDelete,
}: {
  provider: ModelProviderInstanceView;
  portal?: ModelProviderView["portal"];
  credentialStores: CredentialStoreConfig[];
  onEdit?: () => void;
  onDelete?: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const storeId = provider.credential?.store_id;
  const store = credentialStores.find((candidate) => candidate.id === storeId);
  const storeName = store?.name ?? (storeId === KEYCHAIN_STORE_ID ? t("credentialStores.keychain") : storeId);
  const enabledProtocols = PROTOCOLS.filter(({ id }) => provider.protocols[id]);
  const protocolSummary = enabledProtocols.length === 1
    ? enabledProtocols[0].label
    : enabledProtocols.length > 1
      ? t("models.protocolCount", { count: enabledProtocols.length })
      : "";
  const validPortal = portal && portal.url.startsWith("https://") ? portal : null;
  const portalLabel = validPortal ? t(({
    "api-key": "models.getApiKey",
    console: "models.openProviderConsole",
    setup: "models.providerSetupGuide",
  } as const)[validPortal.kind]) : "";

  useEffect(() => {
    setMenuOpen(false);
  }, [provider.id]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const copyBaseUrl = async () => {
    if (!provider.base_url) return;
    try {
      await copyToClipboard(provider.base_url);
      toast.show({ kind: "success", msg: t("models.copiedValue", { label: t("models.baseUrl") }) });
    } catch (error) {
      toast.show({ kind: "error", msg: t("models.copyValueFailed", { error: formatError(error) }) });
    }
  };

  const openPortal = () => {
    if (!validPortal) return;
    setMenuOpen(false);
    void openUrl(validPortal.url).catch((error) => {
      toast.show({ kind: "error", msg: t("models.openProviderLinkFailed", { error: formatError(error) }) });
    });
  };

  const hasMoreItems = Boolean(validPortal || provider.base_url || onDelete);

  return (
    <header className="arca-provider-header">
      <div className="arca-provider-header-main">
        <ProviderGlyph id={provider.provider} name={provider.name} size={36} />
        <div className="arca-provider-header-copy">
          <div className="arca-provider-header-title-row">
            <h1 title={provider.name}>{provider.name}</h1>
            {provider.auth_requirement !== "none" && (
              <span
                className="arca-provider-auth-pill"
                data-saved={Boolean(storeName) || undefined}
                title={storeName ? t("models.credentialSavedIn", { store: storeName }) : t("models.credentialNotSaved")}
              >
                <span className="arca-provider-auth-dot" aria-hidden="true" />
                <span>{storeName ?? t("models.credentialNotSaved")}</span>
              </span>
            )}
          </div>
          <div className="arca-provider-header-meta">
            {provider.base_url && (
              <button
                type="button"
                className="arca-provider-url-chip"
                title={t("models.copyValue", { label: t("models.baseUrl") })}
                aria-label={t("models.copyValue", { label: t("models.baseUrl") })}
                onClick={() => void copyBaseUrl()}
              >
                <code>{provider.base_url}</code>
                <CopyIcon className="w-3 h-3 arca-provider-url-copy-icon" />
              </button>
            )}
            {provider.base_url && protocolSummary && (
              <span className="arca-provider-meta-dot" aria-hidden="true">·</span>
            )}
            {protocolSummary && (
              <span
                className="arca-provider-meta-proto"
                title={enabledProtocols.map(({ label }) => label).join(" · ")}
              >
                {protocolSummary}
              </span>
            )}
          </div>
        </div>
      </div>

      <div className="arca-provider-header-actions">
        <button
          className="btn-secondary arca-provider-edit-btn"
          type="button"
          disabled={!onEdit}
          title={t("models.editProvider")}
          onClick={onEdit}
        >
          <EditIcon className="w-3.5 h-3.5" />
          <span>{t("common.edit")}</span>
        </button>
        {hasMoreItems && (
          <div className="arca-provider-more-wrap" ref={menuRef}>
            <button
              type="button"
              className="btn-secondary arca-provider-more-btn"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-label={t("models.moreActions")}
              title={t("models.moreActions")}
              onClick={() => setMenuOpen((open) => !open)}
            >
              <MoreHorizontalIcon className="w-4 h-4" />
            </button>
            {menuOpen && (
              <div className="arca-provider-more-menu" role="menu">
                {validPortal && (
                  <button
                    type="button"
                    role="menuitem"
                    className="arca-provider-more-item"
                    onClick={openPortal}
                  >
                    <KeyRoundIcon className="w-3.5 h-3.5 shrink-0" />
                    <span>{portalLabel}</span>
                  </button>
                )}
                {provider.base_url && (
                  <button
                    type="button"
                    role="menuitem"
                    className="arca-provider-more-item"
                    onClick={() => {
                      setMenuOpen(false);
                      void copyBaseUrl();
                    }}
                  >
                    <CopyIcon className="w-3.5 h-3.5 shrink-0" />
                    <span>{t("models.copyBaseUrl")}</span>
                  </button>
                )}
                {onDelete && (validPortal || provider.base_url) && (
                  <div className="arca-provider-more-sep" role="separator" />
                )}
                {onDelete && (
                  <button
                    type="button"
                    role="menuitem"
                    className="arca-provider-more-item"
                    data-danger="true"
                    onClick={() => {
                      setMenuOpen(false);
                      onDelete();
                    }}
                  >
                    <TrashIcon className="w-3.5 h-3.5 shrink-0" />
                    <span>{t("models.deleteProvider")}</span>
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </header>
  );
}

const ModelList = memo(function ModelList({
  linked,
  profiles,
  providerInstances,
  providers,
  metadata,
  selectedProfileId,
  hideProviderIcon = false,
  onOpen,
  onDelete,
}: {
  linked: ReadonlyMap<string, string[]> | null;
  profiles: ModelProfileView[];
  providerInstances: ModelProviderInstanceView[];
  providers: ModelProviderView[];
  metadata: Record<string, ModelsDevMetadata>;
  selectedProfileId: string | null;
  hideProviderIcon?: boolean;
  onOpen: (profileId: string) => void;
  onDelete?: (profile: ModelProfileView) => Promise<void>;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const [copyingId, setCopyingId] = useState<string | null>(null);
  const copyPending = useRef(false);
  const instanceIndex = useMemo(() => new Map(providerInstances.map((item) => [item.id, item])), [providerInstances]);
  const templateIndex = useMemo(() => new Map(providers.map((item) => [item.id, item.name])), [providers]);
  const copyCurl = async (profile: ModelProfileView) => {
    if (copyPending.current) return;
    copyPending.current = true;
    setCopyingId(profile.id);
    try {
      await copyToClipboard(await exportModelCurl(profile.id, true));
      toast.show({ kind: "success", msg: t("models.curlCopied") });
    } catch (error) {
      toast.show({ kind: "error", msg: t("models.curlCopyFailed", { error: formatError(error) }) });
    } finally {
      copyPending.current = false;
      setCopyingId(null);
    }
  };
  return (
    <div className="arca-asset-list arca-model-list" role="list" aria-label={t("models.asset")}>
      {profiles.map((profile) => {
        const provider = instanceIndex.get(profile.provider_id ?? "");
        const providerName = provider?.name ?? templateIndex.get(profile.provider) ?? profile.provider;
        const profileMetadata = metadata[profile.id];
        const displayName = readableModelName(profile, providerName, profileMetadata);
        const contextWindow = profile.context_window ?? profileMetadata?.contextWindow;
        const copyLabel = `${t("models.copyCurl")} · ${displayName}`;
        const deleteLabel = `${t("common.delete")} · ${displayName}`;
        return (
          <div role="listitem" key={profile.id} className="arca-model-card">
            <button
              type="button"
              className="arca-asset-list-row arca-model-list-row"
              data-selected={profile.id === selectedProfileId ? "true" : undefined}
              aria-label={t("models.openDetails", { name: profile.name })}
              onClick={() => onOpen(profile.id)}
            >
              <div className="arca-asset-list-identity arca-model-list-identity">
                {!hideProviderIcon && (
                  <ProviderGlyph id={profile.provider || "custom"} name={providerName} size={30} />
                )}
                <span className="arca-asset-list-copy">
                  <strong title={displayName}>{displayName}</strong>
                  <code title={profile.model}>{profile.model}</code>
                </span>
              </div>
              <div className="arca-model-card-footer">
                <span className="arca-model-protocol-pill" title={protocolLabel(profile.protocol)}>
                  <span className="arca-model-protocol-dot" data-protocol={profile.protocol} />
                  <span>{protocolLabel(profile.protocol)}</span>
                </span>
                {contextWindow && (
                  <span
                    className="arca-model-list-context"
                    aria-label={`${t("models.context")} ${formatTokens(contextWindow)}`}
                    title={`${t("models.contextWindow")}: ${contextWindow.toLocaleString()} tokens`}
                  >
                    <span>{t("models.context")}</span>
                    <strong>{formatTokens(contextWindow)}</strong>
                  </span>
                )}
              </div>
            </button>
            {linked && <LinkedAgents ids={linked.get(profile.id)}/>}
            <div className="arca-model-card-actions">
              <button type="button" className="arca-model-card-action"
                aria-label={copyLabel} title={copyLabel}
                aria-busy={copyingId === profile.id}
                disabled={copyingId !== null}
                onClick={(e) => { e.stopPropagation(); void copyCurl(profile); }}>
                <TerminalIcon className="w-4 h-4" />
              </button>
              <button type="button" className="arca-model-card-action arca-model-card-delete"
                aria-label={deleteLabel} title={deleteLabel}
                disabled={!onDelete || copyingId === profile.id}
                onClick={(e) => { e.stopPropagation(); void onDelete?.(profile); }}>
                <TrashIcon className="w-4 h-4" />
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
});

function ModelInspector({
  agentIds,
  profile,
  providerName,
  provider,
  metadata,
  onClose,
  onEdit,
}: {
  agentIds?: string[];
  profile: ModelProfileView;
  providerName: string;
  provider: ModelProviderInstanceView | null;
  metadata?: ModelsDevMetadata;
  onClose: () => void;
  onEdit?: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const contextWindow = profile.context_window ?? metadata?.contextWindow;
  const maxOutputTokens = profile.max_output_tokens ?? metadata?.maxOutputTokens;
  const capabilities = [
    metadata?.toolCall && t("models.tools"),
    metadata?.structuredOutput && t("models.structuredOutput"),
    metadata?.modalities?.some((modality) => modality !== "text") && t("models.multimodal"),
  ].filter((item): item is Exclude<typeof item, false | undefined> => Boolean(item));
  const showReasoning = profile.reasoning !== undefined || metadata?.reasoning === true;
  const requestUrl = provider
    ? fullRequestUrl(
        provider.base_url,
        provider.protocols[profile.protocol]?.endpoint_path ?? "",
      )
    : "";
  const priceSummary = [
    metadata?.inputCost != null && t("models.inputMetric", { value: formatCatalogCost(metadata.inputCost) }),
    metadata?.outputCost != null && t("models.outputPriceMetric", { value: formatCatalogCost(metadata.outputCost) }),
  ].filter(Boolean).join(" · ");
  const copyValue = async (label: string, value: string) => {
    try {
      await copyToClipboard(value);
      toast.show({ kind: "success", msg: t("models.copiedValue", { label }) });
    } catch (error) {
      toast.show({ kind: "error", msg: t("models.copyValueFailed", { error: formatError(error) }) });
    }
  };
  const copyAction = (label: string, value: string) => (
    <button
      type="button"
      aria-label={t("models.copyValue", { label })}
      title={t("models.copyValue", { label })}
      onClick={() => void copyValue(label, value)}
    >
      <CopyIcon className="w-3.5 h-3.5" />
    </button>
  );
  return (
    <ResourceInspector
      title={readableModelName(profile, providerName, metadata)}
      avatar={<Avatar seed={profile.name} kind="model" size={40} />}
      subtitle={<Badge tone="neutral">{protocolLabel(profile.protocol)}</Badge>}
      onClose={onClose}
      footer={
          <button className="btn-primary" type="button" disabled={!onEdit} onClick={onEdit}>
            <EditIcon className="w-4 h-4" />
            {t("common.edit")}
          </button>
      }
    >
      <LinkedAgents ids={agentIds} detail/>
      {(contextWindow || maxOutputTokens || capabilities.length > 0 || priceSummary) && (
        <InspectorMetrics>
          {contextWindow && (
            <InspectorMetric icon={<LayersIcon />} label={t("models.context")} value={formatTokens(contextWindow)} />
          )}
          {maxOutputTokens && (
            <InspectorMetric icon={<GaugeIcon />} label={t("models.outputLimit")} value={formatTokens(maxOutputTokens)} />
          )}
          {capabilities.length > 0 && (
            <InspectorMetric icon={<SparklesIcon />} label={t("models.capabilities")} value={capabilities.join(" · ")} />
          )}
          {priceSummary && (
            <InspectorMetric icon={<KeyIcon />} label={t("models.catalogPrice")} value={priceSummary} />
          )}
        </InspectorMetrics>
      )}
      {metadata?.description && <p className="arca-model-inspector-description">{metadata.description}</p>}
      <section className="arca-model-inspector-fields" aria-label={t("models.detailsFields")}>
        <InspectorField icon={<LayersIcon />} label={t("models.provider")}>{providerName}</InspectorField>
        <InspectorField icon={<NetworkIcon />} label={t("models.protocol")}>{protocolLabel(profile.protocol)}</InspectorField>
        {showReasoning && (
          <InspectorField icon={<SparklesIcon />} label={t("models.reasoningMode")}>
            {profile.reasoning === undefined
              ? t("models.reasoningAuto")
              : profile.reasoning
                ? t("models.reasoningOn")
                : t("models.reasoningOff")}
          </InspectorField>
        )}
        {metadata?.releaseDate && <InspectorField icon={<CalendarIcon />} label={t("models.releaseDate")}>{metadata.releaseDate}</InspectorField>}
        <InspectorField icon={<TerminalIcon />} label={t("models.modelId")} mono wide action={copyAction(t("models.modelId"), profile.model)}>{profile.model}</InspectorField>
        <InspectorField
          icon={<LinkIcon />}
          label={t("models.fullRequestUrl")}
          mono
          wide
          action={requestUrl ? copyAction(t("models.fullRequestUrl"), requestUrl) : undefined}
        >
          {requestUrl || t("common.notSet")}
        </InspectorField>
        {profile.env_key && <InspectorField icon={<KeyIcon />} label={t("models.environmentVariable")} mono wide>{profile.env_key}</InspectorField>}
      </section>
    </ResourceInspector>
  );
}

function providerHostLabel(baseUrl: string | null | undefined) {
  const raw = baseUrl?.trim();
  if (!raw) return null;
  try {
    return new URL(raw).host || raw;
  } catch {
    return raw.replace(/^https?:\/\//i, "").split("/")[0] || raw;
  }
}

function providerSearchRank(provider: ModelProviderView, needle: string): number | null {
  const names = [provider.name, provider.id, ...(provider.aliases ?? [])].map((name) => name.toLowerCase());
  if (names.includes(needle)) return 0;
  if (names.some((name) => name.startsWith(needle))) return 1;
  if (names.some((name) => name.includes(needle))) return 2;

  const urls = [
    provider.base_url,
    provider.default_base_url,
    ...provider.additional_endpoints.map(({ base_url }) => base_url),
  ].map((url) => url?.toLowerCase() ?? "");
  const hosts = urls.map(providerHostLabel);
  if (urls.includes(needle) || hosts.includes(needle)) return 3;
  if (hosts.some((host) => host?.includes(needle))) return 4;

  const matchesEndpoint = urls.some((url) => url.includes(needle))
    || Object.values(provider.protocols).some((config) => {
      const path = config?.endpoint_path ?? "";
      return path.toLowerCase().includes(needle)
        || fullRequestUrl(provider.base_url ?? "", path).toLowerCase().includes(needle);
    });
  return matchesEndpoint ? 5 : null;
}

function ProviderCatalogDialog({
  providers,
  onClose,
  onUse,
}: {
  providers: ModelProviderView[];
  onClose: () => void;
  onUse: (provider: ModelProviderView) => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const gridRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const customProvider = useMemo(
    () => providers.find((provider) => provider.id === "custom") ?? null,
    [providers],
  );
  const catalogProviders = useMemo(
    () => providers
      .filter((provider) => provider.id !== "custom")
      .sort((left, right) => left.name.localeCompare(right.name, "en", { sensitivity: "base" })),
    [providers],
  );
  const needle = query.trim().toLowerCase();
  const visibleProviders = useMemo(() => {
    if (!needle) return catalogProviders;

    return catalogProviders
      .flatMap((provider) => {
        const rank = providerSearchRank(provider, needle);
        return rank === null ? [] : [{ provider, rank }];
      })
      .sort((left, right) => left.rank - right.rank)
      .map(({ provider }) => provider);
  }, [catalogProviders, needle]);
  const selected = visibleProviders.find((provider) => provider.id === selectedId)
    ?? visibleProviders[0]
    ?? null;
  const activeSelectedId = selected?.id ?? "";

  useLayoutEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
  }, [needle]);

  const updateQuery = (value: string) => {
    setQuery(value);
    setSelectedId("");
  };

  const moveSelection = useCallback((delta: number) => {
    if (visibleProviders.length === 0) return;
    const idx = visibleProviders.findIndex((provider) => provider.id === activeSelectedId);
    const nextIdx = idx < 0
      ? 0
      : Math.max(0, Math.min(visibleProviders.length - 1, idx + delta));
    const next = visibleProviders[nextIdx];
    if (!next) return;
    setSelectedId(next.id);
    const target = gridRef.current?.querySelector<HTMLElement>(`[data-provider-id="${CSS.escape(next.id)}"]`);
    target?.scrollIntoView({ block: "nearest" });
  }, [visibleProviders, activeSelectedId]);

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (isImeKey(event.nativeEvent)) return;
    const cols = typeof window !== "undefined" && window.innerWidth <= 700 ? 1 : 2;
    if (event.key === "ArrowRight") {
      event.preventDefault();
      moveSelection(1);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      moveSelection(-1);
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      moveSelection(cols);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      moveSelection(-cols);
    } else if (event.key === "Enter" && event.target === searchRef.current && selected) {
      event.preventDefault();
      onUse(selected);
    }
  };

  return (
    <DialogShell
      className="arca-dialog-provider-catalog"
      kind="picker"
      size="wide"
      title={t("models.providerCatalogTitle")}
      onClose={onClose}
      headerContent={(
        <div className="arca-provider-catalog-header-search">
          <SearchIcon className="arca-provider-catalog-search-icon" />
          <ImeInput
            ref={searchRef}
            autoFocus
            data-modal-initial-focus
            type="search"
            className="arca-provider-catalog-search-input"
            value={query}
            onChange={(event) => updateQuery(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={t("models.searchProviders")}
            aria-label={t("models.searchProviders")}
            spellCheck={false}
          />
          {query && (
            <button
              type="button"
              className="arca-provider-catalog-search-clear"
              aria-label={t("models.clearSearch")}
              title={t("models.clearSearch")}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => {
                updateQuery("");
                searchRef.current?.focus();
              }}
            >
              <XIcon className="w-2.5 h-2.5" />
            </button>
          )}
        </div>
      )}
      footerStart={customProvider ? (
        <button
          type="button"
          className="arca-provider-catalog-custom-btn"
          onClick={() => onUse(customProvider)}
        >
          <PlusIcon className="w-3.5 h-3.5 shrink-0" />
          <span>{t("models.customProviderAction")}</span>
        </button>
      ) : undefined}
      footerEnd={(
        <div className="arca-provider-catalog-footer-actions">
          {selected && (
            <span className="arca-provider-catalog-selection-label" title={selected.name}>
              {t("models.selectedProvider", { name: selected.name })}
            </span>
          )}
          <button
            type="button"
            className="btn-primary"
            disabled={!selected}
            onClick={() => selected && onUse(selected)}
          >
            {t("models.useProviderTemplate")}
          </button>
        </div>
      )}
    >
      <div className="arca-provider-catalog-wrap" onKeyDown={handleKeyDown}>
        <div ref={listRef} className="arca-provider-catalog">
          {visibleProviders.length > 0 ? (
            <div
              ref={gridRef}
              className="arca-provider-catalog-grid"
              role="radiogroup"
              aria-label={t("models.providerCatalogTitle")}
            >
              {visibleProviders.map((provider) => {
                const isSelected = provider.id === activeSelectedId;
                const host = providerHostLabel(provider.base_url);
                return (
                  <button
                    type="button"
                    role="radio"
                    aria-checked={isSelected}
                    data-provider-id={provider.id}
                    data-selected={isSelected ? "true" : undefined}
                    className="arca-provider-catalog-item"
                    key={provider.id}
                    onClick={() => setSelectedId(provider.id)}
                    onDoubleClick={() => onUse(provider)}
                  >
                    <span className="arca-provider-catalog-icon">
                      <ProviderGlyph id={provider.id} name={provider.name} size={30} />
                    </span>
                    <span className="arca-provider-catalog-copy">
                      <strong>{provider.name}</strong>
                      <code title={provider.base_url ?? undefined}>
                        {host ?? t("models.providerEndpointRequired")}
                      </code>
                    </span>
                    <span className="arca-provider-catalog-check" aria-hidden="true">
                      <CheckIcon className="w-2.5 h-2.5" />
                    </span>
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="arca-provider-catalog-empty">{t("models.noProviderMatches")}</div>
          )}
        </div>
        <div className="arca-provider-catalog-fade" aria-hidden="true" />
      </div>
    </DialogShell>
  );
}

function ModelProfileDialog({
  initial,
  initialModelId,
  providerInstances,
  providerTemplates,
  preferredProviderId,
  onBack,
  onClose,
  onReview,
  presentation = "dialog",
}: {
  initial: ModelProfileView | null;
  initialModelId?: string;
  providerInstances: ModelProviderInstanceView[];
  providerTemplates: ModelProviderView[];
  preferredProviderId?: string | null;
  onBack?: () => void;
  onClose: () => void;
  onReview: (profile: ModelProfile) => Promise<void>;
  presentation?: "dialog" | "inspector";
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const preferredProvider = providerInstances.find((provider) =>
    provider.id === (initial?.provider_id ?? preferredProviderId),
  ) ?? null;
  const [draft, setDraft] = useState<ModelProfile>(() => initial ?? {
    ...emptyProfile(),
    model: initialModelId ?? "",
    provider_id: preferredProvider?.id ?? "",
    provider: preferredProvider?.provider ?? "",
    protocol: defaultProtocol(preferredProvider?.protocols,
      providerTemplates.find((template) => template.id === preferredProvider?.provider)?.default_protocol),
    base_url: preferredProvider?.base_url ?? "",
  });
  const [busy, setBusy] = useState(false);
  const [protocolChosen, setProtocolChosen] = useState(Boolean(initial));
  const [urlCopied, setUrlCopied] = useState(false);
  const providerInstance = providerInstances.find((provider) => provider.id === draft.provider_id) ?? null;
  const availableProtocols = PROTOCOLS.filter(({ id }) => providerInstance?.protocols[id]);
  const endpointPath = providerInstance?.protocols[draft.protocol]?.endpoint_path ?? "";
  const requestUrl = providerInstance
    ? fullRequestUrl(providerInstance.base_url, endpointPath)
    : "";
  const displayBaseUrl = providerInstance?.base_url ? providerInstance.base_url.replace(/\/+$/, "") : "";
  const displayEndpointPath = endpointPath ? (endpointPath.startsWith("/") ? endpointPath : `/${endpointPath}`) : "";
  const contextValid = draft.context_window == null
    || (Number.isSafeInteger(draft.context_window) && draft.context_window > 0);
  const outputValid = draft.max_output_tokens == null
    || (Number.isSafeInteger(draft.max_output_tokens) && draft.max_output_tokens > 0);
  const valid = Boolean(providerInstance && requestUrl && draft.model.trim() && contextValid && outputValid && !busy);
  const reasoningValue = draft.reasoning === undefined ? "auto" : draft.reasoning ? "on" : "off";
  const reasoningOptions = [
    { value: "auto", label: t("models.reasoningAuto") },
    { value: "on", label: t("models.reasoningOn") },
    { value: "off", label: t("models.reasoningOff") },
  ];

  const selectProvider = (providerId: string) => {
    const provider = providerInstances.find((candidate) => candidate.id === providerId);
    if (!provider) return;
    setDraft((current) => ({
      ...current,
      provider_id: provider.id,
      provider: provider.provider,
      protocol: protocolChosen && provider.protocols[current.protocol] ? current.protocol
        : defaultProtocol(provider.protocols,
            providerTemplates.find((template) => template.id === provider.provider)?.default_protocol),
      base_url: provider.base_url,
      env_key: undefined,
    }));
  };
  const save = async () => {
    if (!valid) return;
    setBusy(true);
    try {
      await onReview({ ...draft, id: initial?.id ?? "", name: draft.name.trim(), model: draft.model.trim() });
    } catch (error) {
      toast.show({ kind: "error", msg: t("models.saveFailed"), details: error });
    } finally {
      setBusy(false);
    }
  };
  const copyRequestUrl = async () => {
    if (!requestUrl) return;
    try {
      await copyToClipboard(requestUrl);
      setUrlCopied(true);
      window.setTimeout(() => setUrlCopied(false), 1400);
      toast.show({ kind: "success", msg: t("models.copiedValue", { label: t("models.fullRequestUrl") }) });
    } catch (error) {
      toast.show({ kind: "error", msg: t("models.copyValueFailed", { error: formatError(error) }) });
    }
  };
  const providerIdentity = initial ? (
    <div className="arca-model-editor-provider-select">
      <FormSelect ariaLabel={t("models.provider")} value={draft.provider_id ?? ""}
        placeholder={t("models.providerPlaceholder")}
        options={providerInstances.map((provider) => ({ value: provider.id, label: provider.name }))}
        onChange={selectProvider} disabled={busy} />
    </div>
  ) : <span className="arca-model-editor-provider-name" title={providerInstance?.name}>{providerInstance?.name ?? t("models.providerRequired")}</span>;
  const providerGlyph = (
    <ProviderGlyph
      id={providerInstance?.provider ?? initial?.provider ?? "custom"}
      name={providerInstance?.name ?? initial?.name ?? "Provider"}
      size={28}
    />
  );
  const dialogLeading = onBack ? (
    <div className="arca-model-editor-leading-with-back">
      <button
        type="button"
        className="arca-model-editor-back"
        aria-label={t("models.backToCatalog")}
        title={t("models.backToCatalog")}
        onClick={onBack}
      >
        <ArrowLeftIcon className="w-4 h-4" />
      </button>
      {providerGlyph}
    </div>
  ) : providerGlyph;
  const footer = <>
    <button type="button" className="btn-secondary" disabled={busy} onClick={onClose}>{t("common.cancel")}</button>
    <button type="button" className="btn-primary" disabled={!valid} onClick={() => void save()}>
      {initial ? busy ? t("common.saving") : t("common.save")
        : busy ? t("models.addingAction") : t("models.addModelAction")}
    </button>
  </>;
  const form = (
    <div className="arca-model-form arca-model-editor-form">
      <label className="arca-model-editor-id">
        <span>{t("models.modelId")}</span>
        <input autoFocus data-modal-initial-focus className="arca-model-field"
          aria-label={t("models.modelId")} value={draft.model} spellCheck={false}
          autoComplete="off" autoCorrect="off" autoCapitalize="none"
          placeholder={t("models.modelIdPlaceholder")}
          onChange={(event) => setDraft({ ...draft, model: event.currentTarget.value })} />
      </label>
      <div className="arca-model-form-grid">
        <label>
          <span>{t("models.optionalName")}</span>
          <input className="arca-model-field" value={draft.name}
            onChange={(event) => setDraft({ ...draft, name: event.currentTarget.value })}
            placeholder={t("models.generatedNameShort")} />
        </label>
        <div className="arca-model-form-field">
          <span>{t("models.protocol")}</span>
          <FormSelect ariaLabel={t("models.protocol")} value={draft.protocol}
            options={availableProtocols.map(({ id, label }) => ({ value: id, label }))}
            onChange={(protocol) => {
              setProtocolChosen(true);
              setDraft({ ...draft, protocol: protocol as ModelProtocol });
            }} />
        </div>
      </div>
      <div className="arca-model-editor-capabilities">
        <label>
          <span>{t("models.contextWindow")} <small>tokens</small></span>
          <input type="number" min={1} step={1} className="arca-model-field"
            value={draft.context_window ?? ""} aria-invalid={!contextValid || undefined}
            placeholder={t("models.modelDefault")}
            onChange={(event) => setDraft({ ...draft,
              context_window: event.currentTarget.value ? Number(event.currentTarget.value) : undefined })} />
          {!contextValid && <ToastNotice kind="warning" delay={500} message={t("models.positiveIntegerRequired")} />}
        </label>
        <label>
          <span>{t("models.maxOutput")} <small>tokens</small></span>
          <input type="number" min={1} step={1} className="arca-model-field"
            value={draft.max_output_tokens ?? ""} aria-invalid={!outputValid || undefined}
            placeholder={t("models.modelDefault")}
            onChange={(event) => setDraft({ ...draft,
              max_output_tokens: event.currentTarget.value ? Number(event.currentTarget.value) : undefined })} />
          {!outputValid && <ToastNotice kind="warning" delay={500} message={t("models.positiveIntegerRequired")} />}
        </label>
        <div className="arca-model-form-field">
          <span>{t("models.reasoningMode")}</span>
          <FormSelect
            ariaLabel={t("models.reasoningMode")}
            value={reasoningValue}
            options={reasoningOptions}
            onChange={(value) => setDraft({
              ...draft,
              reasoning: value === "auto" ? undefined : value === "on",
            })}
          />
        </div>
      </div>
      <div className="arca-model-form-field arca-model-editor-endpoint-field">
        <span>{t("models.fullRequestUrl")}</span>
        <div className="arca-model-editor-endpoint-row" title={requestUrl || t("models.fullRequestUrlUnavailable")}>
          <code className="arca-model-editor-endpoint-url">
            {requestUrl ? (
              <>
                <span className="arca-model-editor-endpoint-base">{displayBaseUrl}</span>
                <span className="arca-model-editor-endpoint-path">{displayEndpointPath}</span>
              </>
            ) : (
              <span className="arca-model-editor-endpoint-empty">{t("models.fullRequestUrlUnavailable")}</span>
            )}
          </code>
          <button
            type="button"
            className="arca-model-editor-endpoint-copy"
            disabled={!requestUrl}
            title={t("models.copyValue", { label: t("models.fullRequestUrl") })}
            aria-label={t("models.copyValue", { label: t("models.fullRequestUrl") })}
            onClick={() => void copyRequestUrl()}
          >
            {urlCopied
              ? <CheckIcon className="w-3.5 h-3.5 text-[var(--color-green)]" />
              : <CopyIcon className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>
    </div>
  );
  if (presentation === "inspector" && initial) {
    return <ResourceInspector title={t("models.editTitle")} avatar={<span className="arca-model-editor-avatar">{providerGlyph}</span>}
      subtitle={providerIdentity} onClose={onClose} footer={footer}>
      {form}
    </ResourceInspector>;
  }
  return <DialogShell className="arca-dialog-model-editor" kind="editor" size="wide"
    leading={dialogLeading} title={initial ? t("models.editTitle") : t("models.manualAdd")}
    subtitle={providerIdentity} busy={busy} onClose={onClose} footerEnd={footer}>
    {form}
  </DialogShell>;
}

function ModelProviderDialog({
  initial,
  providerTemplate,
  providers,
  credentialStores,
  onClose,
  onReview,
}: {
  initial: ModelProviderInstanceView | null;
  providerTemplate: ModelProviderView | null;
  providers: ModelProviderView[];
  credentialStores: CredentialStoreConfig[];
  onClose: () => void;
  onReview: (provider: ModelProviderConfig, credential?: string, storeId?: string) => Promise<void>;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const initialProviderType = initial?.provider ?? providerTemplate?.id ?? "";
  const template = providerTemplate
    ?? providers.find((provider) => provider.id === initialProviderType)
    ?? null;
  const templateConnection = providerTemplateConnection(template);
  const initialProtocols = initial
    ? Object.fromEntries(
        Object.entries(initial.protocols)
          .map(([protocol, config]) => [protocol, { ...config! }]),
      ) as ModelProviderConfig["protocols"]
    : templateConnection.protocols;
  const savedCredential = initial?.credential;
  const authRequirement = initial?.auth_requirement ?? template?.default_auth_requirement
    ?? (initialProviderType === "custom" ? "optional" : "required");
  const [draft, setDraft] = useState<ModelProviderConfig>({
    id: initial?.id ?? "",
    name: initial?.name ?? providerTemplate?.name ?? "",
    provider: initialProviderType,
    base_url: initial?.base_url ?? templateConnection.base_url,
    model_catalog_url: initial?.model_catalog_url,
    protocols: initialProtocols,
    auth_requirement: authRequirement,
  });
  const defaultPortal = template?.portal;
  const [portalUrl, setPortalUrl] = useState(initial?.portal_url ?? defaultPortal?.url ?? "");
  const [portalUrlFocused, setPortalUrlFocused] = useState(false);
  const [protocolPaths, setProtocolPaths] = useState<Record<ModelProtocol, string>>(
    Object.fromEntries(
      PROTOCOLS.map(({ id }) => [
        id,
        initialProtocols[id]?.endpoint_path ?? providerTemplatePath(template, id, initial?.base_url),
      ]),
    ) as Record<ModelProtocol, string>,
  );
  const [selectedProtocol, setSelectedProtocol] = useState<ModelProtocol>(
    defaultProtocol(initialProtocols, template?.default_protocol),
  );
  const [credential, setCredential] = useState("");
  const [storeId, setStoreId] = useState(savedCredential?.store_id ?? KEYCHAIN_STORE_ID);
  const [clearCredential, setClearCredential] = useState(false);
  const [revealedCredential, setRevealedCredential] = useState("");
  const [credentialLoading, setCredentialLoading] = useState(false);
  const [credentialReadError, setCredentialReadError] = useState<string | null>(null);
  const credentialReadGeneration = useRef(0);
  const [credentialVisible, setCredentialVisible] = useState(false);
  const [routeCopied, setRouteCopied] = useState(false);
  const routeCopyTimer = useRef<number | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => () => {
    credentialReadGeneration.current += 1;
    if (routeCopyTimer.current !== null) window.clearTimeout(routeCopyTimer.current);
  }, []);
  const enabledProtocols = PROTOCOLS.filter(({ id }) => Boolean(draft.protocols[id]));
  const selectedProtocolInfo = PROTOCOLS.find(({ id }) => id === selectedProtocol) ?? PROTOCOLS[0];
  const selectedProtocolPath = protocolPaths[selectedProtocol];
  const selectedProtocolPreview = fullRequestUrl(draft.base_url, selectedProtocolPath);
  const selectedProtocolEnabled = Boolean(draft.protocols[selectedProtocol]);
  const normalizedBaseUrl = normalizeBaseUrl(draft.base_url);
  const normalizedModelCatalogUrl = draft.model_catalog_url
    ? normalizeModelCatalogUrl(draft.model_catalog_url) ?? undefined
    : undefined;
  const normalizedPortalUrl = portalUrl.trim() ? normalizeProviderPortalUrl(portalUrl) : null;
  const portal = normalizedPortalUrl
    ? { url: normalizedPortalUrl, kind: defaultPortal?.kind ?? (authRequirement === "none" ? "setup" : "api-key") }
    : undefined;
  const portalCustomized = portalUrl.trim() !== (defaultPortal?.url ?? "");
  const protocolsValid = enabledProtocols.length > 0
    && enabledProtocols.every(({ id }) => {
      const path = draft.protocols[id]?.endpoint_path ?? "";
      return Boolean(normalizeEndpointPath(path) && fullRequestUrl(draft.base_url, path));
    });
  const storeOptions = credentialStores.map((store) => ({ value: store.id, label: store.name }));
  if (!storeOptions.some(({ value }) => value === KEYCHAIN_STORE_ID)) {
    storeOptions.unshift({ value: KEYCHAIN_STORE_ID, label: t("credentialStores.keychain") });
  }
  const changingStore = Boolean(savedCredential && savedCredential.store_id !== storeId);
  const enteredCredential = Boolean(credential.trim());
  const preserveCredential = Boolean(savedCredential && !enteredCredential && !clearCredential && !changingStore);
  const sourceValid = enteredCredential
    ? storeOptions.some(({ value }) => value === storeId)
    : !changingStore && (authRequirement !== "required" || preserveCredential);
  const valid = Boolean(
    draft.name.trim()
      && draft.provider.trim()
      && normalizedBaseUrl
      && (!draft.model_catalog_url || normalizedModelCatalogUrl)
      && (!portalUrl.trim() || normalizedPortalUrl)
      && protocolsValid
      && sourceValid
      && !busy
      && !credentialLoading,
  );

  const toggleCredentialVisibility = async () => {
    if (credentialVisible) {
      setCredentialVisible(false);
      setRevealedCredential("");
      return;
    }
    if (!preserveCredential || !initial) {
      setCredentialVisible(true);
      return;
    }
    const generation = ++credentialReadGeneration.current;
    setCredentialLoading(true);
    setCredentialReadError(null);
    try {
      const value = await revealModelProviderCredential(initial.id);
      if (credentialReadGeneration.current !== generation) return;
      setRevealedCredential(value);
      setCredentialVisible(true);
    } catch (error) {
      if (credentialReadGeneration.current === generation) setCredentialReadError(formatError(error));
    } finally {
      if (credentialReadGeneration.current === generation) setCredentialLoading(false);
    }
  };

  const hideRevealedCredential = () => {
    setRevealedCredential("");
    setCredentialVisible(false);
    setCredentialReadError(null);
  };

  const save = async () => {
    if (!valid) return;
    setBusy(true);
    try {
      const protocols = Object.fromEntries(
        Object.entries(draft.protocols)
          .filter(([, config]) => config?.endpoint_path.trim())
          .map(([protocol, config]) => [
            protocol,
            { endpoint_path: normalizeEndpointPath(config!.endpoint_path)! },
          ]),
      ) as ModelProviderConfig["protocols"];
      await onReview({
        ...draft,
        name: draft.name.trim(),
        provider: draft.provider.trim(),
        base_url: normalizedBaseUrl!,
        model_catalog_url: normalizedModelCatalogUrl,
        portal_url: normalizedPortalUrl && normalizedPortalUrl !== defaultPortal?.url
          ? normalizedPortalUrl : undefined,
        protocols,
        credential: preserveCredential ? savedCredential : undefined,
      }, enteredCredential ? credential : clearCredential ? "" : undefined, enteredCredential ? storeId : undefined);
    } catch (error) {
      toast.show({ kind: "error", msg: t("models.saveFailed"), details: error });
    } finally {
      setBusy(false);
    }
  };

  const dialogName = initial?.name || providerTemplate?.name || draft.name || t("models.provider");
  const displayBaseUrl = normalizedBaseUrl || draft.base_url.trim().replace(/\/+$/, "") || "https://...";
  const activeCredentialNotice = clearCredential ? t("models.credentialClearPending")
    : changingStore && !enteredCredential ? t("models.credentialMoveRequiresKey")
      : null;

  const copySelectedRoute = async () => {
    if (!selectedProtocolPreview) return;
    try {
      await copyToClipboard(selectedProtocolPreview);
      setRouteCopied(true);
      if (routeCopyTimer.current !== null) window.clearTimeout(routeCopyTimer.current);
      routeCopyTimer.current = window.setTimeout(() => setRouteCopied(false), 1200);
      toast.show({ kind: "success", msg: t("models.copiedValue", { label: t("models.fullRequestUrl") }) });
    } catch (error) {
      toast.show({ kind: "error", msg: t("models.copyValueFailed", { error: formatError(error) }) });
    }
  };

  return (
    <DialogShell
      className="arca-dialog-provider-editor"
      kind="editor"
      size="wide"
      leading={<ProviderGlyph id={draft.provider} name={dialogName} size={28} />}
      title={initial
        ? t("models.editProviderNamed", { name: dialogName })
        : t("models.addProviderNamed", { name: dialogName })}
      busy={busy}
      onClose={onClose}
      footerEnd={(
        <>
          <button type="button" className="btn-secondary" disabled={busy} onClick={onClose}>
            {t("common.cancel")}
          </button>
          <button type="button" className="btn-primary" disabled={!valid} onClick={() => void save()}>
            {busy ? t("common.saving") : t("common.save")}
          </button>
        </>
      )}
    >
      <div className="arca-model-form arca-provider-form">
        <section className="arca-provider-group" aria-label={t("models.provider")}>
          <div className="arca-provider-basic-grid">
            <label>
              <span>{t("models.providerNameShort")}</span>
              <input
                autoFocus
                className="arca-model-field"
                value={draft.name}
                onChange={(event) => setDraft({ ...draft, name: event.target.value })}
              />
            </label>
            <label>
              <span>{t("models.baseUrl")}</span>
              <input
                aria-label={t("models.baseUrl")}
                className="arca-model-field arca-provider-mono-field"
                value={draft.base_url}
                onChange={(event) => setDraft({ ...draft, base_url: event.currentTarget.value })}
                placeholder={template?.setup?.base_url_placeholder ?? "https://gateway.example.com/api/v2"}
                spellCheck={false}
              />
              {draft.base_url && !normalizedBaseUrl && <ToastNotice kind="warning" delay={500} message={t("models.invalidBaseUrl")} />}
              {template?.setup && <small className="arca-provider-setup-hint">{t(`models.providerSetup.${template.setup.hint}`)}</small>}
            </label>
          </div>

          {authRequirement !== "none" && (
            <div className="arca-provider-credential" role="region" aria-label={t("models.apiKey")}>
              <div className="arca-provider-basic-grid">
                <div className="arca-model-form-field">
                  <span>{t("credentialStores.title")}</span>
                  <FormSelect ariaLabel={t("credentialStores.title")} value={storeId} options={storeOptions}
                    disabled={busy || credentialLoading || clearCredential} placeholder={storeId}
                    onChange={(value) => {
                      setStoreId(value);
                      hideRevealedCredential();
                    }} />
                </div>
                <div className="arca-model-form-field arca-provider-credential-field">
                  <span>{t("models.apiKey")}</span>
                  <div className="arca-provider-credential-input">
                    <input
                      type={!credentialVisible ? "password" : "text"}
                      autoComplete="new-password"
                      aria-label={t("models.apiKey")}
                      value={revealedCredential || credential}
                      disabled={busy || credentialLoading}
                      onChange={(event) => {
                        const value = event.target.value;
                        setRevealedCredential("");
                        setCredential(value);
                        if (value.trim()) setClearCredential(false);
                        setCredentialReadError(null);
                      }}
                      placeholder={activeCredentialNotice
                        ?? (preserveCredential
                          ? "••••••••"
                          : authRequirement === "required" ? t("models.enterCredential") : t("models.optionalCredential"))}
                    />
                    <button
                      type="button"
                      className="arca-provider-icon-button"
                      aria-label={credentialVisible ? t("models.hideApiKey") : t("models.showApiKey")}
                      title={credentialVisible ? t("models.hideApiKey") : t("models.showApiKey")}
                      disabled={busy || credentialLoading}
                      aria-busy={credentialLoading}
                      onClick={() => void toggleCredentialVisibility()}
                    >
                      {credentialVisible
                        ? <EyeOffIcon className="w-4 h-4" />
                        : <EyeIcon className="w-4 h-4" />}
                    </button>
                    {authRequirement === "optional" && savedCredential && (
                      <button
                        type="button"
                        className="arca-provider-icon-button"
                        aria-label={t(clearCredential ? "models.keepSavedApiKey" : "models.deleteSavedApiKey")}
                        title={t(clearCredential ? "models.keepSavedApiKey" : "models.deleteSavedApiKey")}
                        disabled={busy || credentialLoading}
                        onClick={() => {
                          setCredential("");
                          setClearCredential((clear) => !clear);
                          setStoreId(savedCredential.store_id);
                          hideRevealedCredential();
                        }}
                      >
                        {clearCredential ? <RefreshIcon className="w-4 h-4" /> : <TrashIcon className="w-4 h-4" />}
                      </button>
                    )}
                  </div>
                </div>
              </div>

              {credentialReadError && (
                <ToastNotice
                  message={t("models.revealApiKeyFailed", { error: credentialReadError })}
                  action={(
                    <button type="button" className="btn-ghost" disabled={credentialLoading} onClick={() => void toggleCredentialVisibility()}>
                      <RefreshIcon className="w-4 h-4" />{t("common.retry")}
                    </button>
                  )}
                />
              )}
            </div>
          )}

          <div className="arca-model-form-field arca-provider-portal">
            <div className="arca-provider-field-head">
              <span>{t("models.providerPortalUrl")}</span>
              {portalCustomized && defaultPortal && (
                <button type="button" className="arca-provider-portal-reset" onClick={() => setPortalUrl(defaultPortal.url)}>
                  {t("models.providerPortalReset")}
                </button>
              )}
            </div>
            <div className="arca-provider-portal-joined">
              <input
                type="text"
                aria-label={t("models.providerPortalUrl")}
                className="arca-provider-portal-input"
                value={portalUrlFocused ? portalUrl : readablePortalUrl(portalUrl)}
                title={portalUrl}
                onFocus={(event) => {
                  const field = event.currentTarget;
                  setPortalUrlFocused(true);
                  requestAnimationFrame(() => field.select());
                }}
                onBlur={() => setPortalUrlFocused(false)}
                onChange={(event) => setPortalUrl(event.currentTarget.value)}
                placeholder="https://provider.example.com/api-keys"
                autoCapitalize="off"
                autoCorrect="off"
                spellCheck={false}
              />
              <ProviderPortalButton portal={portal} variant="addon" />
            </div>
            {portalUrl.trim() && !normalizedPortalUrl && (
              <ToastNotice kind="warning" delay={500} message={t("models.invalidProviderPortalUrl")} />
            )}
          </div>

          <label className="arca-provider-model-catalog-field">
            <span>{t("models.modelCatalogUrl")}</span>
            <input
              aria-label={t("models.modelCatalogUrl")}
              className="arca-model-field arca-provider-mono-field"
              value={draft.model_catalog_url ?? ""}
              onChange={(event) => setDraft({
                ...draft,
                model_catalog_url: event.currentTarget.value || undefined,
              })}
              placeholder="https://gateway.example.com/v1/models"
              spellCheck={false}
            />
            {draft.model_catalog_url && !normalizedModelCatalogUrl && (
              <ToastNotice kind="warning" delay={500} message={t("models.invalidModelCatalogUrl")} />
            )}
          </label>
        </section>

        <section className="arca-provider-group arca-provider-protocols" aria-label={t("models.supportedProtocols")}>
          <div className="arca-provider-section-head">
            <strong>{t("models.protocolsShort")}</strong>
            {enabledProtocols.length === 0 && (
              <ToastNotice kind="warning" delay={500} message={t("models.protocolRequired")} />
            )}
          </div>
          <div className="arca-provider-protocol-list">
            {PROTOCOLS.map((protocol) => {
              const enabled = Boolean(draft.protocols[protocol.id]);
              const path = protocolPaths[protocol.id];
              const pathSummary = normalizeEndpointPath(path) ?? "—";
              const selected = selectedProtocol === protocol.id;
              return (
                <article
                  className="arca-provider-protocol"
                  data-enabled={enabled ? "true" : undefined}
                  data-selected={selected ? "true" : undefined}
                  key={protocol.id}
                >
                  <button
                    type="button"
                    className="arca-provider-protocol-trigger"
                    aria-pressed={selected}
                    onClick={() => setSelectedProtocol(protocol.id)}
                  >
                    <ProtocolBrandMark protocol={protocol.id} />
                    <span className="arca-provider-protocol-copy">
                      <strong>{protocol.label}</strong>
                      <code className="arca-provider-protocol-path" title={pathSummary}>{pathSummary}</code>
                    </span>
                  </button>
                  <label className="arca-provider-protocol-toggle">
                    <input
                      aria-label={protocol.label}
                      className="arca-provider-protocol-switch-input"
                      type="checkbox"
                      role="switch"
                      checked={enabled}
                      onChange={(event) => {
                        const checked = event.target.checked;
                        setSelectedProtocol(protocol.id);
                        setDraft((current) => {
                          const protocols = { ...current.protocols };
                          if (checked) protocols[protocol.id] = { endpoint_path: protocolPaths[protocol.id] };
                          else delete protocols[protocol.id];
                          return { ...current, protocols };
                        });
                      }}
                    />
                    <span className="arca-provider-protocol-switch" aria-hidden="true" />
                  </label>
                </article>
              );
            })}
          </div>
          <div
            className="arca-provider-protocol-editor"
            data-enabled={selectedProtocolEnabled ? "true" : undefined}
          >
            <div
              className="arca-provider-route-builder"
              data-enabled={selectedProtocolEnabled ? "true" : undefined}
              data-invalid={selectedProtocolPath && !normalizeEndpointPath(selectedProtocolPath) ? "true" : undefined}
            >
              <div className="arca-provider-route-prefix" title={displayBaseUrl}>
                <span className="arca-provider-route-base">{displayBaseUrl}</span>
              </div>
              <input
                aria-label={`${selectedProtocolInfo.label} ${t("models.endpointPath")}`}
                className="arca-provider-route-path"
                value={selectedProtocolPath}
                onChange={(event) => {
                  const endpointPath = event.currentTarget.value;
                  setProtocolPaths((current) => ({ ...current, [selectedProtocol]: endpointPath }));
                  if (selectedProtocolEnabled) {
                    setDraft((current) => ({
                      ...current,
                      protocols: {
                        ...current.protocols,
                        [selectedProtocol]: { endpoint_path: endpointPath },
                      },
                    }));
                  }
                }}
                placeholder={DEFAULT_ENDPOINT_PATHS[selectedProtocol]}
                spellCheck={false}
              />
              <button
                type="button"
                className="arca-provider-route-copy"
                disabled={!selectedProtocolPreview}
                aria-label={t("common.copy")}
                title={selectedProtocolPreview || t("models.fullRequestUrl")}
                onClick={() => void copySelectedRoute()}
              >
                {routeCopied
                  ? <CheckIcon className="w-3.5 h-3.5 text-[var(--color-green)]" />
                  : <CopyIcon className="w-3.5 h-3.5" />}
              </button>
              <output
                aria-label={t("models.fullRequestUrl")}
                className="sr-only"
              >
                {selectedProtocolPreview || "—"}
              </output>
            </div>
            {selectedProtocolEnabled && selectedProtocolPath && !normalizeEndpointPath(selectedProtocolPath) && (
              <ToastNotice kind="warning" delay={500} message={t("models.invalidEndpointPath")} />
            )}
          </div>
        </section>
      </div>
    </DialogShell>
  );
}
