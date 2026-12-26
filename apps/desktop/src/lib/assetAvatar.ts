const ASSET_AVATAR_PALETTE = [
  "#303030",
  "#373737",
  "#3E3E3E",
  "#454545",
  "#4C4C4C",
  "#535353",
  "#5A5A5A",
  "#616161",
  "#686868",
  "#6F6F6F",
  "#565656",
  "#626262",
] as const;

export function assetAvatarIndex(seed: string) {
  const normalized = seed.normalize("NFKC").trim().toLocaleLowerCase();
  let hash = 2166136261;
  for (const character of normalized) {
    hash ^= character.codePointAt(0) ?? 0;
    hash = Math.imul(hash, 16777619) >>> 0;
  }
  return hash % ASSET_AVATAR_PALETTE.length;
}

export function assetAvatarColor(seed: string) {
  return ASSET_AVATAR_PALETTE[assetAvatarIndex(seed)];
}
