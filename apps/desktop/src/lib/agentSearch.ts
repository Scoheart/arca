export type AgentGroup = "pinned" | "builtin" | "custom";
type Entry = { id: string; name: string; builtin: boolean; category?: string | null };

const typeNames: Record<string,string> = { desktop: "Desktop", cli: "CLI", ide: "IDE", plugin: "Extension", web: "Web" };

export function agentTypeLabel(type: string) {
  return typeNames[type.toLowerCase()] ?? (type.charAt(0).toUpperCase() + type.slice(1));
}

export function agentSearchRows<T extends Entry>(
  agents: T[], pins: string[], group: AgentGroup, query: string, typeLabel?: (agent: T) => string,
): T[] {
  const needle = query.toLowerCase().trim();
  if (!needle) {
    if (group === "pinned") {
      const byId = new Map(agents.map(agent => [agent.id, agent]));
      return pins.flatMap(id => byId.get(id) ?? []);
    }
    return agents.filter(agent => agent.builtin === (group === "builtin"));
  }
  const terms = needle.split(/\s+/);
  return agents.flatMap(agent => {
    const id = agent.id.toLowerCase(), name = agent.name.toLowerCase();
    const text = [id, name, agent.category?.toLowerCase(), typeLabel?.(agent).toLowerCase()].join(" ");
    if (!terms.every(term => text.includes(term))) return [];
    const rank = id === needle ? 0 : name === needle ? 1 :
      id.startsWith(needle) || name.startsWith(needle) ? 2 : 3;
    return [{ agent, rank }];
  }).sort((a, b) => a.rank - b.rank).map(row => row.agent);
}
