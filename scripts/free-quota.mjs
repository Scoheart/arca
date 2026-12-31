// Public quota contract. No account, credential, wallet balance or executable fields.

const record = (x) => !!x && typeof x === "object" && !Array.isArray(x);
const only = (x, keys) => Object.keys(x).every((k) => keys.includes(k));
const id = (x) =>
  typeof x === "string" &&
  /^[a-z0-9][a-z0-9._-]{0,99}$/.test(x) &&
  !["constructor", "prototype"].includes(x);
function validLimit(x, documented) {
  if (
    !record(x) ||
    !only(x, ["unit", "scope", "amount", "period", "reset", "timezone"]) ||
    (!(documented && x.amount === "undisclosed") &&
      (typeof x.amount !== "number" ||
        !Number.isFinite(x.amount) ||
        x.amount <= 0 ||
        x.amount > Number.MAX_SAFE_INTEGER ||
        (!["usd", "cny", "inr", "credits", "seconds", "minutes"].includes(String(x.unit)) &&
          !Number.isSafeInteger(x.amount)))) ||
    typeof x.unit !== "string" ||
    ![
      "requests",
      "tokens",
      "input_tokens",
      "output_tokens",
      "credits",
      "usd",
      "cny",
      "inr",
      "moderations",
      "neurons",
      "seconds",
      "minutes",
      "images",
      "characters",
      "concurrency",
      "pages",
      "messages",
    ].includes(x.unit) ||
    typeof x.scope !== "string" ||
    !["account", "organization", "project", "key", "model", "global_model", "unknown"].includes(
      x.scope,
    ) ||
    typeof x.period !== "string" ||
    !["minute", "hour", "day", "week", "month", "year", "once", "instant", "unknown"].includes(
      x.period,
    ) ||
    (x.period === "instant") !== (x.unit === "concurrency")
  )
    return false;
  if (x.reset === undefined) return x.timezone === undefined;
  if (["instant", "once", "unknown"].includes(x.period)) return false;
  if (x.reset === "rolling") return x.timezone === undefined;
  if (x.reset !== "calendar" || typeof x.timezone !== "string" || !x.timezone) return false;
  try {
    return Boolean(
      new Intl.DateTimeFormat("en", { timeZone: x.timezone }).resolvedOptions().timeZone,
    );
  } catch {
    return false;
  }
}
export function validQuota(q) {
  if (!record(q)) return false;
  if (q.status === "unknown")
    return (
      only(q, ["status", "reason"]) &&
      typeof q.reason === "string" &&
      ["no_terms", "unresolved", "not_applicable"].includes(q.reason)
    );
  if (
    (q.status !== "verified" && q.status !== "documented") ||
    !only(q, ["status", "pool", "benefit", "overage", "source", "checked_at", "plans"]) ||
    !id(q.pool) ||
    typeof q.benefit !== "string" ||
    !["allowance", "trial", "grant", "zero_price", "promotion"].includes(q.benefit) ||
    typeof q.overage !== "string" ||
    !["reject", "throttle", "charge", "unknown"].includes(q.overage) ||
    !Array.isArray(q.plans) ||
    !q.plans.length ||
    q.plans.length > 24
  )
    return false;
  if (q.status === "verified" || q.source !== undefined || q.checked_at !== undefined) {
    if (
      typeof q.source !== "string" ||
      typeof q.checked_at !== "string" ||
      !/^\d{4}-\d\d-\d\d$/.test(q.checked_at) ||
      !Number.isFinite(Date.parse(q.checked_at)) ||
      new Date(q.checked_at).toISOString().slice(0, 10) !== q.checked_at
    )
      return false;
    try {
      const u = new URL(q.source);
      if (u.protocol !== "https:" || u.username || u.password || u.search || u.hash) return false;
    } catch {
      return false;
    }
  }
  const ids = new Set();
  for (const plan of q.plans) {
    if (
      !record(plan) ||
      !only(plan, ["id", "limits", "valid_days"]) ||
      (plan.valid_days !== undefined &&
        (typeof plan.valid_days !== "number" ||
          !Number.isSafeInteger(plan.valid_days) ||
          plan.valid_days < 1)) ||
      !id(plan.id) ||
      ids.has(plan.id) ||
      !Array.isArray(plan.limits) ||
      plan.limits.length > 32 ||
      (!plan.limits.length && q.benefit !== "zero_price") ||
      !plan.limits.every((limit) => validLimit(limit, q.status === "documented"))
    )
      return false;
    ids.add(plan.id);
  }
  return true;
}
export function validModelQuotas(models) {
  const seen = new Map();
  for (const model of Object.values(models)) {
    if (!record(model) || (model.free != null && typeof model.free !== "boolean")) return false;
    const q = model.free_quota;
    if (model.free !== true) {
      if (q !== undefined) return false;
      continue;
    }
    if (!validQuota(q)) return false;
    if (q.status === "unknown") continue;
    const signature = JSON.stringify(q);
    if (seen.has(q.pool) && seen.get(q.pool) !== signature) return false;
    seen.set(q.pool, signature);
  }
  return true;
}
export function quotaLabel(q) {
  if (!q) return "";
  if (q.status === "unknown") return "Quota unconfirmed";
  return q.plans
    .map(
      (p) =>
        p.id.replaceAll("_", " ") +
        " · " +
        (p.limits
          .map(
            (l) =>
              (l.amount === "undisclosed"
                ? "Unspecified"
                : l.amount.toLocaleString("en-US", { maximumFractionDigits: 8 })) +
              " " +
              l.unit.replaceAll("_", " ") +
              (l.period === "instant"
                ? ""
                : l.period === "unknown"
                  ? " (period unknown)"
                  : l.period === "once"
                    ? " once"
                    : "/" + l.period) +
              (l.scope === "unknown" ? "" : " · " + l.scope.replaceAll("_", " ")) +
              (l.timezone ? " · " + l.timezone : l.reset === "rolling" ? " · rolling" : ""),
          )
          .join(" + ") || "Zero price · capacity limited") +
        (p.valid_days ? " · valid " + p.valid_days + " days" : ""),
    )
    .join(" / ");
}
