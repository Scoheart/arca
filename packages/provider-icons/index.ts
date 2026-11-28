import aliases from "./aliases.json";

const modules = import.meta.glob<string>("./assets/*.{png,svg,webp,ico}", {
  eager: true,
  query: "?url&no-inline",
  import: "default",
});

const artwork = new Map(
  Object.entries(modules).map(([path, url]) => [
    path.slice("./assets/".length, path.lastIndexOf(".")),
    url,
  ]),
);
const iconAliases = new Map(Object.entries(aliases));

export function providerIconId(id: string): string {
  return iconAliases.get(id) ?? id;
}

export function providerIconUrl(id: string): string | undefined {
  return artwork.get(providerIconId(id));
}
