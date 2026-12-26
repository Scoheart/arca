import builtinAgents from "../../../../packages/data/agents.json" with { type: "json" };

type AgentDeclaration = { subagents?: unknown; hooks?: unknown; startup_agents?: unknown };

export function deckCapabilities(
  agent: { id: string; builtin: boolean; has_subagents?: boolean; has_hooks?: boolean } | undefined,
  hasSubagentProjection = false,
) {
  // Not all versions of the runtime projection expose hooks and startup agents.
  const declared = agent?.builtin ? (builtinAgents as Record<string, AgentDeclaration>)[agent.id] : undefined;
  return {
    subagents: hasSubagentProjection || (agent?.has_subagents ?? Boolean(declared?.subagents)),
    hooks: agent?.has_hooks ?? Boolean(declared?.hooks),
    agents: Boolean(declared?.startup_agents),
  };
}

export interface DeckAgentLike {
  id: string;
  name: string;
}

export interface DeckRelationshipRow {
  ownership?: string;
  desired?: boolean;
  enabled?: boolean | null;
  observed_enabled?: boolean | null;
  active?: boolean | null;
  desired_active?: boolean | null;
  status?: string;
  asset?: { domain?: string; profile_id?: string };
}

export interface DeckProfileName {
  id: string;
  name: string;
}

export function resolveEffectiveDeckAgentId(ids: string[], selectedId: string): string {
  return ids.includes(selectedId) ? selectedId : ids[0] ?? "";
}

export function buildDeckAgentOrder<T extends DeckAgentLike>(
  agents: T[],
  pinnedIds: string[],
  configuredIds: string[],
  isVisible: (agent: T) => boolean = () => true,
  family: (agent: T) => string = agent => agent.id,
): T[] {
  const visible = agents.filter(isVisible);
  const byId = new Map(visible.map((agent) => [agent.id, agent]));
  const used = new Set<string>();
  const ordered: T[] = [];
  const append = (id: string) => {
    const agent = byId.get(id);
    if (!agent || used.has(id)) return;
    used.add(id);
    ordered.push(agent);
  };
  pinnedIds.forEach(append);
  configuredIds.forEach(append);
  visible
    .filter(({ id }) => !used.has(id))
    .sort((left, right) => left.name.localeCompare(right.name, undefined, { sensitivity: "base" }))
    .forEach((agent) => ordered.push(agent));
  // Keep the pinned order. Spread variants of one app through the rest
  // of the circle, including across the last → first seam.
  const pinCount = ordered.filter(agent => pinnedIds.includes(agent.id)).length;
  const remaining = ordered.slice(pinCount);
  const deck = ordered.slice(0, pinCount);
  while (remaining.length) {
    const recent = deck.slice(-4).map(family);
    const wrap = deck.slice(0, Math.max(0, 5 - remaining.length)).map(family);
    const index = remaining.findIndex(a => !recent.includes(family(a)) && !wrap.includes(family(a)));
    const alternate = index < 0 ? remaining.findIndex(a => family(a) !== recent.at(-1)
      && (remaining.length > 1 || family(a) !== wrap[0])) : index;
    deck.push(remaining.splice(Math.max(0, alternate), 1)[0]);
  }
  return deck;
}

export function summarizeDeckRelationships(
  rows: DeckRelationshipRow[],
  options: { loading?: boolean; supported?: boolean; installed?: boolean } = {},
): string {
  if (options.loading) return "Loading…";
  if (options.supported === false) return "Not supported";
  if (options.installed === false) return "Not installed";
  const assigned = rows.filter((row) => row.desired === true);
  if (assigned.length === 0) return "Not assigned";
  if (assigned.some((row) => row.status === "unsupported")) return "Not supported";
  if (assigned.some((row) => row.status === "ambiguous" || row.status === "unparseable")) return "Needs review";
  if (assigned.some((row) => row.status === "external-added" || row.status === "external-changed" || row.status === "external-removed")) return "External change";

  const expected = assigned.filter((row) => row.enabled === true).length;
  if (assigned.some((row) => row.observed_enabled == null)) return `${expected} desired · state unknown`;
  const observed = assigned.filter((row) => row.observed_enabled === true).length;
  const hasDrift = assigned.some((row) => row.enabled !== row.observed_enabled);
  return hasDrift ? `${observed} on · ${expected} desired` : `${observed} of ${assigned.length} on`;
}

export function resolveDeckModelLabel(
  rows: DeckRelationshipRow[],
  profiles: DeckProfileName[],
  activeProfileId?: string | null,
  options: { loading?: boolean; error?: boolean; installed?: boolean; supported?: boolean } = {},
): string {
  if (options.loading) return "Loading…";
  if (options.error) return "Unavailable";
  if (options.installed === false) return "Not installed";
  if (options.supported === false) return "Not supported";

  const byId = new Map(profiles.map((profile) => [profile.id, profile.name]));
  const modelRows = rows.filter((row) => row.asset?.domain === "model");
  const observed = modelRows.find((row) => row.active === true);
  if (observed?.ownership === "external") return "External";
  // Core's capability holds the assignment. Only inventory confirms activation.
  const actualId = observed?.asset?.profile_id;
  const desiredId = modelRows.find((row) => row.desired_active === true)?.asset?.profile_id ?? activeProfileId;
  if (actualId && !byId.has(actualId)) return "Unavailable";
  if (actualId) {
    const activeName = byId.get(actualId)!;
    return desiredId && desiredId !== actualId && byId.has(desiredId)
      ? `${activeName} · pending`
      : activeName;
  }
  if (desiredId) return byId.has(desiredId) ? `${byId.get(desiredId)} · pending` : "Unavailable";
  return "Not configured";
}

export function shouldAutoSelectSkillsTab(
  initialTab: string | undefined,
  hasSkillsOnlyConfiguration: boolean,
): boolean {
  return initialTab === undefined && hasSkillsOnlyConfiguration;
}
