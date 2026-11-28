import { providerIconId, providerIconUrl } from "../../../../packages/provider-icons";

export { providerIconUrl };

const FALLBACK_COLORS = ["#3568D4", "#16856B", "#B84A62", "#9A6618", "#5E55B8", "#277B91"];

function fallbackColor(id: string) {
  let hash = 0;
  for (const char of id) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return FALLBACK_COLORS[hash % FALLBACK_COLORS.length];
}

export function ProviderGlyph({
  id,
  name,
  size = 26,
}: {
  id: string;
  name?: string;
  size?: number;
}) {
  const iconId = providerIconId(id);
  const logo = providerIconUrl(id);
  const label = (name || id).trim()[0]?.toUpperCase() ?? "?";
  const radius = Math.round(size * 0.28);

  return (
    <span
      aria-hidden="true"
      data-provider-icon={logo ? iconId : "fallback"}
      className="arca-provider-glyph"
      style={{
        width: size,
        height: size,
        borderRadius: radius,
        background: logo ? "#fff" : fallbackColor(id),
      }}
    >
      <span className="arca-provider-glyph-fallback" style={{ fontSize: Math.round(size * 0.46) }}>
        {label}
      </span>
      {logo && (
        <img
          src={logo}
          alt=""
          loading="lazy"
          draggable={false}
          onError={(event) => { event.currentTarget.style.display = "none"; }}
        />
      )}
    </span>
  );
}
