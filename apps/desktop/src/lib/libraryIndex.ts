export type LibraryLayout = "list" | "grid";
export type AgentFilter = string | null; // Empty string shows all. Null selects unlinked items.

export function libraryLayout(value: string | null | undefined): LibraryLayout {
  return value === "grid" ? "grid" : "list";
}

export function selectLibraryItems<T>(
  items: T[],
  agents: (item: T) => readonly string[],
  filter: AgentFilter,
  isVisible: (id: string) => boolean,
) {
  const counts = new Map<string, number>();
  let unassigned = 0;
  const selected = items.filter(item => {
    const ids = new Set(agents(item));
    if (!ids.size) unassigned++;
    ids.forEach(id => {
      if (isVisible(id)) counts.set(id, (counts.get(id) ?? 0) + 1);
    });
    return filter === "" || (filter === null ? !ids.size : ids.has(filter) && isVisible(filter));
  });
  return { items: selected, total: items.length, counts, unassigned };
}
