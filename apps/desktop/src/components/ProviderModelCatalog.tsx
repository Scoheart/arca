import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { formatError } from "../lib/format";
import { loadProviderModelCatalog, providerCatalogKey } from "../lib/providerModelCatalog";
import type { ModelProfileView, ModelProtocol, ModelProviderInstanceView, ProviderModelSummary } from "../lib/types";
import { DialogShell } from "./DialogShell";
import { ImeInput, isImeKey } from "./ImeInput";
import { ProviderGlyph } from "./providerIcons";
import { ToastNotice } from "./Toast";
import { CheckIcon, PlusIcon, RefreshIcon, SearchIcon, XIcon } from "./icons";

const PAGE_SIZE = 40;

function formatCompactContext(tokens: number): string {
  return new Intl.NumberFormat("en-US", {
    notation: "compact",
    maximumFractionDigits: 0,
  }).format(tokens);
}

export function ProviderModelCatalogDialog({
  provider,
  revision,
  profiles,
  protocols,
  defaultProtocolId,
  disabled,
  addingId,
  onAdd,
  onManualAdd,
  onClose,
}: {
  provider: ModelProviderInstanceView;
  revision: number;
  profiles: ModelProfileView[];
  protocols: Array<{ id: ModelProtocol; label: string }>;
  defaultProtocolId: ModelProtocol;
  disabled: boolean;
  addingId: string | null;
  onAdd(model: ProviderModelSummary, protocol: ModelProtocol): Promise<boolean>;
  onManualAdd(prefillModelId?: string): void;
  onClose(): void;
}) {
  const { t } = useTranslation();
  const [models, setModels] = useState<ProviderModelSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [selectedProtocol, setSelectedProtocol] = useState<ModelProtocol>(
    protocols.some((protocol) => protocol.id === defaultProtocolId)
      ? defaultProtocolId
      : (protocols[0]?.id ?? defaultProtocolId),
  );
  const [sessionAdded, setSessionAdded] = useState(0);
  const [rowError, setRowError] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const requestGeneration = useRef(0);
  const previousConnectionKey = useRef<string | null>(null);
  const providerRef = useRef(provider);
  providerRef.current = provider;
  const catalogKey = providerCatalogKey(provider, revision);
  const connectionKey = providerCatalogKey(provider, 0);

  useEffect(() => {
    if (!protocols.some((protocol) => protocol.id === selectedProtocol)) {
      setSelectedProtocol(protocols[0]?.id ?? defaultProtocolId);
    }
  }, [protocols, selectedProtocol, defaultProtocolId]);

  const load = useCallback(async (force = false) => {
    const generation = ++requestGeneration.current;
    setLoading(true);
    setError(null);
    try {
      const result = await loadProviderModelCatalog(providerRef.current, revision, force);
      if (requestGeneration.current === generation) setModels(result);
    } catch (cause) {
      if (requestGeneration.current === generation) setError(formatError(cause));
    } finally {
      if (requestGeneration.current === generation) setLoading(false);
    }
  }, [catalogKey, revision]);

  useEffect(() => {
    if (previousConnectionKey.current !== connectionKey) setModels([]);
    previousConnectionKey.current = connectionKey;
    void load();
    return () => { requestGeneration.current += 1; };
  }, [load, connectionKey]);

  const existingIds = useMemo(() => new Set(
    profiles.filter((profile) => profile.provider_id === provider.id).map((profile) => profile.model),
  ), [profiles, provider.id]);

  const trimmedQuery = query.trim();
  const filteredModels = useMemo(() => {
    const needle = trimmedQuery.toLocaleLowerCase();
    if (!needle) return models;
    return models.filter((model) =>
      `${model.id} ${model.name ?? ""}`.toLocaleLowerCase().includes(needle),
    );
  }, [models, trimmedQuery]);

  const remainingCount = useMemo(
    () => models.filter((model) => !existingIds.has(model.id)).length,
    [models, existingIds],
  );

  const activeProtocolInfo = protocols.find((protocol) => protocol.id === selectedProtocol) ?? protocols[0];
  const validProtocol = Boolean(activeProtocolInfo);

  const handleQuickAdd = async (model: ProviderModelSummary) => {
    if (!activeProtocolInfo || disabled || addingId !== null) return;
    setRowError(null);
    try {
      const ok = await onAdd(model, activeProtocolInfo.id);
      if (ok) setSessionAdded((count) => count + 1);
    } catch (cause) {
      setRowError(formatError(cause));
    }
  };

  const handleSearchKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (isImeKey(event.nativeEvent)) return;
    if (event.key === "Escape" && query) {
      event.preventDefault();
      event.stopPropagation();
      setQuery("");
      setLimit(PAGE_SIZE);
    }
  };

  return (
    <DialogShell
      className="arca-dialog-model-catalog"
      kind="picker"
      size="wide"
      title={t("models.createTitle")}
      onClose={onClose}
      headerStart={(
        <div className="arca-model-catalog-provider-badge" title={provider.name}>
          <ProviderGlyph id={provider.provider} name={provider.name} size={20} />
          <span>{provider.name}</span>
        </div>
      )}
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
            onChange={(event) => {
              setQuery(event.target.value);
              setLimit(PAGE_SIZE);
            }}
            onKeyDown={handleSearchKeyDown}
            placeholder={t("models.searchCatalogModels")}
            aria-label={t("models.searchCatalogModels")}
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
                setQuery("");
                setLimit(PAGE_SIZE);
                searchRef.current?.focus();
              }}
            >
              <XIcon className="w-2.5 h-2.5" />
            </button>
          )}
        </div>
      )}
      headerEnd={(
        <button
          type="button"
          className="arca-dialog-shell-close arca-model-catalog-refresh-btn"
          disabled={loading}
          aria-busy={loading}
          aria-label={t("models.refreshModelCatalog")}
          title={t("models.refreshModelCatalog")}
          onClick={() => void load(true)}
        >
          <RefreshIcon className={loading ? "w-3.5 h-3.5 arca-spin" : "w-3.5 h-3.5"} />
        </button>
      )}
      status={protocols.length > 1 ? (
        <div className="arca-model-catalog-proto-bar">
          <span>{t("models.catalogProtocolLabel")}</span>
          <div className="arca-model-catalog-proto-pills" role="radiogroup" aria-label={t("models.protocol")}>
            {protocols.map((protocol) => {
              const active = protocol.id === activeProtocolInfo?.id;
              return (
                <button
                  key={protocol.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  data-active={active ? "true" : undefined}
                  className="arca-model-catalog-proto-pill"
                  onClick={() => setSelectedProtocol(protocol.id)}
                >
                  <span className="arca-model-protocol-dot" data-protocol={protocol.id} />
                  <span>{protocol.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      ) : undefined}
      footerStart={(
        <button
          type="button"
          className="arca-provider-catalog-custom-btn"
          onClick={() => onManualAdd(trimmedQuery || undefined)}
        >
          <PlusIcon className="w-3.5 h-3.5 shrink-0" />
          <span>{t("models.manualAddAction")}</span>
        </button>
      )}
      footerEnd={(
        <div className="arca-provider-catalog-footer-actions">
          {!loading && !error && (
            <span className="arca-provider-catalog-selection-label">
              {sessionAdded > 0
                ? t("models.catalogAddedSession", { count: sessionAdded })
                : t("models.catalogAvailableCount", { count: remainingCount })}
            </span>
          )}
          <button type="button" className="btn-primary" onClick={onClose}>
            {t("models.done")}
          </button>
        </div>
      )}
    >
      <div className="arca-model-catalog-dialog-body">
        {rowError && <ToastNotice message={rowError} />}
        {error && (
          <ToastNotice
            message={
              error.includes("credential_missing")
                ? t("models.discoveryNeedsCredential")
                : error.includes("model_discovery_endpoint_invalid")
                  ? t("models.discoveryNeedsEndpoint")
                  : t("models.discoveryError", { error })
            }
          />
        )}
        {loading && models.length === 0 ? (
          <div className="arca-model-catalog-empty" role="status">{t("models.loadingModelCatalog")}</div>
        ) : !loading && !error && filteredModels.length === 0 ? (
          <div className="arca-model-catalog-empty">
            <p>
              {trimmedQuery
                ? t("models.noModelCatalogMatches")
                : models.length > 0
                  ? t("models.catalogAllAdded")
                  : t("models.catalogEmpty")}
            </p>
            {trimmedQuery && (
              <button
                type="button"
                className="arca-model-catalog-empty-manual"
                onClick={() => onManualAdd(trimmedQuery)}
              >
                {t("models.catalogAddManualForQuery", { query: trimmedQuery })}
              </button>
            )}
          </div>
        ) : filteredModels.length > 0 ? (
          <>
            <div className="arca-model-catalog-cards" role="list" aria-label={t("models.availableModels")}>
              {filteredModels.slice(0, limit).map((model) => {
                const isAdded = existingIds.has(model.id);
                const isBusy = addingId === model.id;
                const title = (model.name || "").trim();
                const hasDistinctName = Boolean(title && title !== model.id);
                return (
                  <article
                    key={model.id}
                    className="arca-model-catalog-card"
                    role="listitem"
                    aria-label={t("models.catalogCandidate", { name: model.name || model.id })}
                  >
                    <div className="arca-model-catalog-card-main">
                      <div className="arca-model-catalog-card-idline">
                        <code className="arca-model-catalog-card-id" title={model.id}>{model.id}</code>
                        {model.context_length != null && model.context_length > 0 && (
                          <span className="arca-model-catalog-context">
                            {formatCompactContext(model.context_length)}
                          </span>
                        )}
                      </div>
                      {hasDistinctName && (
                        <span className="arca-model-catalog-card-name" title={title}>{title}</span>
                      )}
                    </div>
                    <div className="arca-model-catalog-card-action">
                      {isAdded ? (
                        <span className="arca-model-catalog-added-pill">
                          <CheckIcon className="w-3 h-3 shrink-0" />
                          <span>{t("models.addedModels")}</span>
                        </span>
                      ) : (
                        <button
                          type="button"
                          className="btn-secondary arca-model-catalog-add"
                          disabled={disabled || !validProtocol || addingId !== null || loading}
                          aria-busy={isBusy}
                          aria-label={t("models.addCatalogModel", { name: model.name || model.id })}
                          onClick={() => void handleQuickAdd(model)}
                        >
                          <PlusIcon className="w-3.5 h-3.5" />
                          <span>{isBusy ? t("models.addingAction") : t("models.addAction")}</span>
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
            {filteredModels.length > limit && (
              <button
                type="button"
                className="arca-model-catalog-more btn-ghost"
                onClick={() => setLimit((current) => current + PAGE_SIZE)}
              >
                {t("models.showMoreAvailable", { count: Math.min(PAGE_SIZE, filteredModels.length - limit) })}
              </button>
            )}
          </>
        ) : null}
      </div>
    </DialogShell>
  );
}
