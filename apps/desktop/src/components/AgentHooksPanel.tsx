import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type { HookDefinition } from "../lib/types";
import { AgentResourceActions } from "./AgentResourcePanel";
import { ChevronDownIcon, HookMarkIcon, PlusIcon, TrashIcon } from "./icons";
import { SearchBar } from "./ui";

const eventOrder = new Map<string, number>([
  "SessionStart",
  "UserPromptSubmit",
  "PreToolUse",
  "PermissionRequest",
  "PostToolUse",
  "Stop",
  "StopFailure",
  "SessionEnd",
  "Notification",
].map((event, index) => [event, index]));

function rankOf(event: string) {
  return eventOrder.get(event) ?? eventOrder.size + Number(!event);
}

export function AgentHooksPanel({
  agentName,
  hooks,
  busy,
  onAdd,
  onCreate,
  onInspect,
  onRemove,
}: {
  agentName: string;
  hooks: HookDefinition[];
  busy: boolean;
  onAdd(): void;
  onCreate(): void;
  onInspect(hook: HookDefinition): void;
  onRemove(name: string): void;
}) {
  const { t } = useTranslation();
  const headingId = useId();
  const [query, setQuery] = useState("");
  const needle = query.trim().toLocaleLowerCase();

  const groups = useMemo(() => {
    const byEvent = new Map<string, { hook: HookDefinition; index: number }[]>();
    for (const [index, hook] of hooks.entries()) {
      const event = hook.event.trim();
      const item = { hook, index };
      const entries = byEvent.get(event);
      if (entries) entries.push(item);
      else byEvent.set(event, [item]);
    }
    return Array.from(byEvent, ([event, items]) => ({ event, items }))
      .sort((first, second) => rankOf(first.event) - rankOf(second.event) || first.event.localeCompare(second.event, "en"));
  }, [hooks]);

  const visibleGroups = groups.flatMap(({ event, items }) => {
    const label = eventOrder.has(event) ? t(`agentHooks.events.${event}`) : event || t("agentHooks.unspecifiedEvent");
    const matching = !needle || event.toLocaleLowerCase().includes(needle) || label.toLocaleLowerCase().includes(needle)
      ? items
      : items.filter(({ hook }) =>
          [hook.name, hook.display_name, hook.description, hook.matcher, hook.command, hook.command_windows]
            .some((value) => value?.toLocaleLowerCase().includes(needle)),
        );
    return matching.length ? [{ event, label, items: matching }] : [];
  });
  const visibleCount = visibleGroups.reduce((count, group) => count + group.items.length, 0);

  return (
    <section className="arca-agent-resource-content" aria-label="Hooks">
      <AgentResourceActions>
        <div className="arca-agent-section-actions">
          {hooks.length > 0 && (
            <div className="arca-consumption-search">
              <SearchBar
                value={query}
                onChange={setQuery}
                placeholder={t("desktop.agentConsumptionPanel.searchCurrent", { value0: "Hooks" })}
              />
              <span role="status">
                {needle
                  ? t("desktop.agentConsumptionPanel.items", { value0: visibleCount, value1: hooks.length })
                  : t("desktop.agentConsumptionPanel.items2", { value0: hooks.length })}
              </span>
            </div>
          )}
          <button type="button" className="btn-primary" aria-label={t("agentHooks.add")} disabled={busy} onClick={onAdd}>
            <PlusIcon className="w-3.5 h-3.5" />
            <span className="arca-consumption-manage-label">{t("agentHooks.add")}</span>
          </button>
        </div>
      </AgentResourceActions>
      {hooks.length === 0 ? (
        <div className="arca-consumption-empty">
          <HookMarkIcon className="w-7 h-7" />
          <strong>{t("agentHooks.empty")}</strong>
          <span>{t("agentHooks.emptyDetail", { agent: agentName })}</span>
          <button type="button" className="btn-secondary" onClick={onCreate}>
            <PlusIcon className="w-4 h-4" />
            {t("agentHooks.create")}
          </button>
        </div>
      ) : visibleGroups.length === 0 ? (
        <div className="arca-consumption-empty" role="status">
          <strong>{t("agentHooks.noMatch")}</strong>
          <button type="button" className="btn-secondary" onClick={() => setQuery("")}>
            {t("agentHooks.clearSearch")}
          </button>
        </div>
      ) : (
        <div className="arca-agent-hook-groups">
          {visibleGroups.map(({ event, label, items }, groupIndex) => {
            const sectionId = `${headingId}-${groupIndex}`;
            return (
              <section key={event} className="arca-agent-hook-group" aria-labelledby={sectionId}>
                <header className="arca-agent-hook-heading">
                  <h4 id={sectionId}>
                    {label !== event && <span>{label}</span>}
                    {label !== event && event && <span aria-hidden="true">·</span>}
                    {event && <code title={event}>{event}</code>}
                  </h4>
                  <span className="arca-agent-hook-count">{items.length}</span>
                </header>
                <ul className="arca-agent-hook-rows" role="list">
                  {items.map(({ hook, index }) => {
                    const name = hook.display_name || hook.name;
                    const matcher = hook.matcher.trim();
                    const removeLabel = t("agentHooks.remove", { agent: agentName, name });
                    return (
                      <li key={`${index}:${hook.name}`} data-enabled={hook.enabled}>
                        <button
                          type="button"
                          className="arca-agent-hook-inspect"
                          aria-label={t("desktop.agentConsumptionPanel.viewDetailsFor", { value0: name })}
                          aria-haspopup="dialog"
                          onClick={(event) => {
                            event.currentTarget.focus({ preventScroll: true });
                            onInspect(hook);
                          }}
                        >
                          <span className="arca-agent-hook-identity">
                            <span className="arca-agent-hook-title">
                              <strong title={name}>{name}</strong>
                              {matcher ? <code title={matcher}>{matcher}</code> : <small>{t("agentHooks.matchAll")}</small>}
                              {hook.hook_type && hook.hook_type !== "command" && (
                                <small className="arca-agent-hook-type" title={hook.hook_type}>{hook.hook_type}</small>
                              )}
                            </span>
                            {hook.description && <span className="arca-agent-hook-description" title={hook.description}>{hook.description}</span>}
                          </span>
                          <span className="arca-agent-hook-status">{t(hook.enabled ? "agentHooks.enabled" : "agentHooks.disabled")}</span>
                          <ChevronDownIcon className="arca-agent-hook-chevron" />
                        </button>
                        <button
                          type="button"
                          className="arca-icon-btn arca-agent-hook-remove"
                          title={removeLabel}
                          aria-label={removeLabel}
                          disabled={busy}
                          onClick={() => onRemove(hook.name)}
                        >
                          <TrashIcon className="w-3.5 h-3.5" />
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </section>
            );
          })}
        </div>
      )}
    </section>
  );
}
