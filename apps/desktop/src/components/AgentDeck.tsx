import { ResourceIcon, type ResourceCategoryId } from "./resourcePresentation";
import { artworkPan } from "./cardArtwork";
import { AgentCardArt } from "./AgentCardArt";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, PointerEvent } from "react";
import type { AgentInfo } from "../lib/types";
import { agentLogoUrl, declaredSurface, resolvedLogoKey } from "./brandIcons";
import { MODAL_DIALOG_SELECTOR } from "./ui";
import { useDeckMotion } from "./useDeckMotion";
import { getAgentRuntimeVersion } from "../lib/agentLaunch";
import { getAgentStartupAgentsState, listAgentHooks } from "../lib/api";
import type { deckCapabilities } from "../lib/agentDeckData";
import { agentTypeLabel } from "../lib/agentSearch";
import { assetPosition, cardCaption, cardAction, cardTextPosition, cardPose, deckGeometry, isRestingCard, movingSlots, nearestIndex } from "./AgentDeckLayout";
import "./AgentDeck.css";

export type AgentDeckTab = ResourceCategoryId;

export interface AgentDeckProps {
  agents: AgentInfo[];
  selectedId: string;
  expanded: boolean;
  onSelect(id: string): void;
  onExpandedChange(next: boolean): void;
  onOpen(tab?: AgentDeckTab): void;
  summary: { model: string; mcps: string; skills: string; subagents: string; extras: ReturnType<typeof deckCapabilities> };
  loading?: boolean;
}

const ink = "#45484e";
const colors = new Map<string, string>();

// Use only the visible ink in the bundled logo. Ignore white tiles and
// antialiased edges, then average the winning color group, not the whole image.
function pigment(image: HTMLImageElement) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 24;
  const ctx = canvas.getContext("2d");
  if (!ctx) return ink;
  try {
    ctx.drawImage(image, 0, 0, 24, 24);
    const data = ctx.getImageData(0, 0, 24, 24).data;
    const groups = new Map<number, number[]>();
    for (let i = 0; i < data.length; i += 4) {
      const r = data[i], g = data[i+1], b = data[i+2];
      if (data[i+3] < 140 || Math.max(r,g,b) - Math.min(r,g,b) < 24) continue;
      const key = (r >> 5) * 64 + (g >> 5) * 8 + (b >> 5);
      const group = groups.get(key) ?? [0,0,0,0];
      group[0] += r; group[1] += g; group[2] += b; group[3]++;
      groups.set(key, group);
    }
    const top = [...groups.values()].sort((a,b) => b[3] - a[3])[0];
    if (!top || top[3] < 3) return ink;
    return "rgb(" + top.slice(0,3).map(value => Math.round(value / top[3])).join(" ") + ")";
  } catch {
    return ink;
  }
}

type Geometry = ReturnType<typeof deckGeometry>;
type Slot = ReturnType<typeof movingSlots>[number];

function AgentCard({ agent, slot, geometry, direction, selected, expanded, progress, onOpen, onClick }: {
  agent: AgentInfo; slot: Slot; geometry: Geometry;
  direction: number; selected: boolean; expanded: boolean; progress: number; onOpen(): void; onClick(): void;
}) {
  const src = agentLogoUrl(agent.id);
  const [logoImage, setLogoImage] = useState<HTMLImageElement | null>(null);
  const [color, setColor] = useState(() => src && colors.get(src) || ink);
  const { x, y, angle, scale, depth, emphasis } = cardPose(geometry, slot.offset, direction);
  const side = slot.offset > 0 ? 1 : 0;
  const surface = declaredSurface(agent.id);
  const label = surface ? agentTypeLabel(surface) : "";
  const title = agent.name + (label ? " · " + label : "");
  const version = useRuntimeVersion(agent.id, selected);
  const caption = cardCaption(label, version);
  const text = cardTextPosition(emphasis, progress, Boolean(caption));
  const right = side * (1 - emphasis);
  const pad = 6.6;
  const style = {
    "--ink": color, "--emphasis": emphasis,
    "--art-pan": artworkPan(slot.offset) + "px",
    "--art-shift": (1 - progress) * 10 + "px",
    "--axis": pad + right * (100 - pad * 2) + "%",
    "--align": -100 * right + "%",
    "--caption-bottom": text.caption + "%",
    "--title-bottom": text.title + "%",
    "--name-limit": geometry.sideLabelW + (geometry.cardW * .82 - geometry.sideLabelW) * emphasis + "px",
    "--name-size": 18 + (Math.min(30,geometry.cardW * .081) - 18) * emphasis + "px",
    "--mark-size": 47 + (Math.min(53,geometry.cardW * .14) - 47) * emphasis + "px",
    width: geometry.cardW, height: geometry.cardH,
    opacity: slot.opacity, zIndex: depth,
    transform: "translate3d(calc(-50% + " + x + "px),calc(-50% + " + y + "px),0) rotate(" + angle + "deg) scale(" + scale + ")",
  } as CSSProperties;
  return <div className="hand-card" style={style} data-side={side ? "right" : "left"}
    aria-current={selected || undefined} aria-hidden={slot.opacity < .5 || undefined}>
    {emphasis > 0 && <AgentCardArt logo={resolvedLogoKey(agent.id)} image={logoImage}/>}
    <button type="button" className="hand-face" aria-expanded={selected ? expanded : undefined}
      aria-label={(!selected ? "Select " : expanded ? "Collapse assets for " : "Expand assets for ") + title}
      tabIndex={slot.opacity < .5 ? -1 : 0} onClick={onClick}>
    <span className="hand-mark" aria-hidden="true">
      {src ? <img src={src} alt="" draggable={false} onLoad={event => {
        setLogoImage(event.currentTarget);
        const tone = colors.get(src) ?? pigment(event.currentTarget);
        colors.set(src, tone);
        setColor(tone);
      }}/> : agent.name.slice(0, 1)}
    </span>
    {caption && <span className="hand-caption" style={{ opacity: emphasis ** 4 }}>{caption}</span>}
    </button>
    <button type="button" className="hand-identity" onClick={onOpen}
      disabled={!selected} aria-hidden={!selected || undefined}
      aria-label={"Open " + title}>
      <strong>{agent.name}</strong>
      <span className="hand-detail" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="24" height="24">
          <rect className="hand-detail-back" x="4" y="5" width="14" height="15" rx="3.5"/>
          <path className="hand-detail-front" fillRule="evenodd" d="M9 4h9a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H9a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3Zm.8 5a.8.8 0 0 0 0 1.6h7.4a.8.8 0 0 0 0-1.6Zm0 4a.8.8 0 0 0 0 1.6h4.3a.8.8 0 0 0 0-1.6Z"/>
        </svg>
      </span>
    </button>
  </div>;
}

const assets = [
  { tab: "models", key: "model", domain: "model", title: "Model", compact: "Model" },
  { tab: "mcps", key: "mcps", domain: "mcp", title: "MCP Servers", compact: "MCP" },
  { tab: "skills", key: "skills", domain: "skill", title: "Skills", compact: "Skills" },
  { tab: "subagents", key: "subagents", domain: "subagent", title: "Subagents", compact: "" },
  { tab: "hooks", key: "hooks", domain: "hook", title: "Hooks", compact: "" },
  { tab: "agents", key: "agents", domain: "startup_agent", title: "Startup Agents", compact: "" },
] as const;

function useNodeWeight(visible: boolean) {
  const { position, move } = useDeckMotion(Number(visible), 18);
  useLayoutEffect(() => move(Number(visible)), [visible, move]);
  return Math.min(1, Math.max(0, position));
}

function AssetDock({ selectedId, geometry, progress, handoff, expanded, onOpen, onExpandedChange, summary }: Pick<AgentDeckProps,
  "selectedId" | "expanded" | "onOpen" | "onExpandedChange" | "summary"> & { geometry: Geometry; progress: number; handoff: number }) {
  const { barW, anchor } = geometry;
  const p = Math.min(1, Math.max(0, progress));
  const height = 46 + 2 * p;
  const { extras } = summary;
  const weights = {
    subagents: useNodeWeight(extras.subagents),
    hooks: useNodeWeight(extras.hooks),
    agents: useNodeWeight(extras.agents),
  };
  const count = 3 + weights.subagents + weights.hooks + weights.agents;
  const segment = barW / count;
  const width = segment + (48 - segment) * Math.min(1, p * 1.45);
  const textAmount = Math.max(0, 1 - (count - 3) * 2.5);
  const symbolSize = 22 - (1 - p) * (2 + 3 * textAmount);
  const statuses = { ...summary, ...useNativeCounts(selectedId, extras) };
  let offset = 0;
  const items = assets.flatMap(asset => {
    const optional = asset.tab === "subagents" || asset.tab === "hooks" || asset.tab === "agents" ? asset.tab : null;
    const weight = optional ? weights[optional] : 1;
    if (!weight) return [];
    const point = assetPosition(geometry, offset + (weight - 1) / 2, count, p);
    offset += weight;
    const opacity = Math.max(0, weight * 1.5 - .5);
    const hidden = optional ? !extras[optional] || opacity < .5 : false;
    return [{ ...asset, ...point, opacity, weight, hidden, end: Math.max(0, point.y - height / 2), status: statuses[asset.key] }];
  });
  const scanning = expanded && p > .97 && handoff < .02;
  return <div className="hand-dock" data-scanning={scanning || undefined} style={{ top: anchor, width: barW }} role="group" aria-label="Agent assets">
    {p > 0 && <svg className="hand-lines" aria-hidden="true" style={{ opacity: Math.max(0, (p - .23) / .77) * (1 - handoff) }}>
      {items.map(({ tab, x, end, opacity }) => {
        const curve = ["M",0,0,"C",0,end * .59,x,end * .41,x,end].join(" ");
        return <g key={tab} opacity={opacity}>
          <path d={curve}/>
          <g className="hand-signal">
            <path d={curve} pathLength="100" className="signal-tail"/>
            <path d={curve} pathLength="100" className="signal-body"/>
            <path d={curve} pathLength="100" className="signal-rim"/>
            <path d={curve} pathLength="100" className="signal-head"/>
          </g>
          <circle cx={x} cy={end} r="2.6"/>
        </g>;
      })}
    </svg>}
    <span className="hand-glass" style={{ opacity: Math.max(0, 1 - p * 4), transform: "translateY(-50%) scaleX(" + (1 - .2*p) + ")" }}/>
    {items.map(({ tab, title, compact, domain, x, y, status, labelWidth, opacity, weight, hidden }) => {
      const amount = status.match(/^(\d+) of \d+ on$/)?.[1];
      return <button key={tab} className="hand-asset" type="button"
        aria-hidden={hidden || undefined} tabIndex={hidden ? -1 : 0}
        style={{ width: width * weight, height, opacity, pointerEvents: hidden ? "none" : undefined, transform: "translate3d(calc(-50% + " + x + "px),calc(-50% + " + y + "px),0)" }}
        aria-label={(expanded ? "Open " : "Expand agent assets, ") + title + ", " + status}
        aria-expanded={expanded} onClick={() => expanded ? onOpen(tab) : onExpandedChange(true)}>
        {tab !== "models" && <span className="hand-divider" style={{ opacity: Math.max(0, 1 - p * 5) }}/>}
        {p === 0 && <span aria-hidden="true" className="hand-tip">
          <strong>{title}</strong><span>{status}</span>
        </span>}
        <span className="hand-node" style={{ opacity: Math.min(1, p * 4) }}/>
        <span className="hand-symbol" style={{ width: symbolSize, height: symbolSize }}>
          <ResourceIcon domain={domain} className="w-full h-full"/>
        </span>
        <span className="hand-short" style={{ maxWidth: textAmount * Math.max(0, 84 * (1 - p * 2.7)), opacity: textAmount * Math.max(0, 1 - p * 4) }}>
          {compact}{amount && <span>{amount}</span>}
        </span>
        <span className="hand-label" style={{ width: labelWidth, opacity: Math.max(0, (p - .64) / .36), visibility: expanded ? "visible" : "hidden" }}>
          <strong>{title}</strong><small title={status} style={{ opacity: 1 - .86 * handoff }}>{status}</small>
        </span>
      </button>;
    })}
    <button type="button" aria-label="Collapse assets" className="hand-fold" aria-hidden={!expanded}
      style={{ opacity: p * (1 - handoff), pointerEvents: expanded ? "auto" : "none" }} tabIndex={expanded ? 0 : -1}
      onClick={() => onExpandedChange(false)}>
      <svg width="15" height="15" viewBox="0 0 16 16"><path d="M4 6l4 4 4-4"/></svg>
    </button>
  </div>;
}

interface Gesture {
  origin: number;
  start: number;
  id: number;
  moved: boolean;
}

export function AgentDeck({ agents, selectedId, loading, expanded, onSelect, onExpandedChange, onOpen, summary }: AgentDeckProps) {
  const deckRef = useRef<HTMLElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const ids = useMemo(() => agents.map(a => a.id), [agents]);
  const order = useMemo(() => ids.join("\0"), [ids]);
  const selectedIndex = Math.max(0, ids.indexOf(selectedId));
  const target = useRef(selectedIndex);
  const lastOrder = useRef(order);
  const direction = useRef(1);
  const gesture = useRef<Gesture | null>(null);
  const skipClick = useRef(false);
  const { position, move, current } = useDeckMotion(selectedIndex, 15);
  const dock = useDeckMotion(Number(expanded), 14);
  const geometry = deckGeometry(size.width, size.height, dock.position);
  // Fade the joint only while the two cards clear each other. The asset
  // buttons stay at fixed hit targets, even on rapid changes of direction.
  const handoff = Math.sin(Math.PI * position) ** 4;
  const startTurn = useCallback((next: number) => {
    // Reversing mid-gesture retraces the same arc instead of swapping heights.
    const from = current.current.position;
    if (Math.abs(from - Math.round(from)) < .035 && next !== from) {
      direction.current = Math.sign(next - from);
    }
  }, [current]);

  useLayoutEffect(() => {
    const root = deckRef.current;
    if (!root) return;
    const measure = () => setSize({ width: root.clientWidth, height: root.clientHeight });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    if (lastOrder.current !== order || ids.length < 2) {
      target.current = selectedIndex;
      lastOrder.current = order;
      move(selectedIndex, true);
      return;
    }
    const next = nearestIndex(target.current, selectedIndex, ids.length);
    if (next !== target.current) {
      startTurn(next);
      const jump = Math.abs(next - target.current) > 3;
      target.current = next;
      move(next, jump);
    }
  }, [selectedIndex, ids, order, move, startTurn]);
  useLayoutEffect(() => dock.move(Number(expanded)), [expanded, dock.move]);

  const choose = useCallback((next: number) => {
    if (ids.length < 2) return;
    startTurn(next);
    target.current = next;
    move(next);
    onSelect(ids[(next % ids.length + ids.length) % ids.length]);
  }, [ids, move, onSelect, startTurn]);
  useEffect(() => {
    const keyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.isComposing ||
        document.querySelector(MODAL_DIALOG_SELECTOR + ',[role="menu"]') ||
        (event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable=true]"))) return;
      if (event.key === "Escape" && expanded) {
        event.preventDefault();
        onExpandedChange(false);
        return;
      }
      if (ids.length > 1 && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
        event.preventDefault();
        choose(target.current + (event.key === "ArrowLeft" ? -1 : 1));
      }
    };
    window.addEventListener("keydown", keyDown);
    return () => window.removeEventListener("keydown", keyDown);
  }, [expanded, ids, choose, onExpandedChange]);

  const drag = (event: PointerEvent<HTMLDivElement>) => {
    const active = gesture.current;
    if (!active || active.id !== event.pointerId) return;
    const dx = active.start - event.clientX;
    if (!active.moved && Math.abs(dx) < 5) return;
    if (!active.moved) event.currentTarget.setPointerCapture(event.pointerId);
    active.moved = true;
    skipClick.current = true;
    const next = active.origin + dx / (geometry.cardW * .78);
    startTurn(next);
    move(next, true);
  };
  const settle = (event: PointerEvent<HTMLDivElement>) => {
    const active = gesture.current;
    if (!active || active.id !== event.pointerId) return;
    gesture.current = null;
    if (!active.moved) return;
    const distance = (active.start - event.clientX) / (geometry.cardW * .78);
    const step = Math.abs(distance) > .19 ? Math.sign(distance) * Math.max(1, Math.round(Math.abs(distance))) : 0;
    choose(event.type === "pointercancel" ? target.current : Math.round(active.origin) + step);
  };
  return <section ref={deckRef} className="agent-hand" aria-label="Agents" aria-busy={loading}>
    {!agents.length ? <p>{loading ? "Loading agents…" : "No agents yet. Use + to add an agent."}</p> :
      size.width > 0 && <>
        <div className="hand-fan" style={{ top: geometry.centerY, height: geometry.cardH }}
          onPointerDown={event => {
            if (!event.isPrimary || event.button !== 0 || ids.length < 2) return;
            skipClick.current = false;
            gesture.current = { id: event.pointerId, origin: position, start: event.clientX, moved: false };
          }}
          onPointerMove={drag} onPointerUp={settle} onPointerCancel={settle}
          onClickCapture={event => {
            if (skipClick.current && event.detail) {
              event.stopPropagation();
              skipClick.current = false;
            }
          }}>
          {movingSlots(ids, position).map(slot => {
            const agent = agents.find(a => a.id === slot.id)!;
            const selected = slot.index === target.current && agent.id === selectedId;
            return <AgentCard key={slot.index + ":" + agent.id} slot={slot} geometry={geometry}
              agent={agent} direction={direction.current} selected={selected}
              expanded={expanded} progress={dock.position} onOpen={() => {
                if (isRestingCard(slot.index, target.current, position)) onOpen();
              }}
              onClick={() => {
                const action = cardAction(selected, isRestingCard(slot.index, target.current, position));
                if (action === "select") choose(slot.index);
                if (action === "toggle") onExpandedChange(!expanded);
              }} />;
          })}
        </div>
        {ids.length > 1 && [-1, 1].map(step => <button type="button" key={step} className="hand-step"
          data-next={step > 0} style={{ top: geometry.centerY }} aria-label={step < 0 ? "Previous agent" : "Next agent"}
          onClick={() => choose(target.current + step)}>
          <svg viewBox="0 0 20 20" width="18" height="18"><path d="m12.5 4-6 6 6 6"/></svg>
        </button>)}
        <AssetDock selectedId={selectedId} geometry={geometry} progress={dock.position} handoff={handoff} expanded={expanded}
          onOpen={onOpen} onExpandedChange={onExpandedChange} summary={summary}/>
      </>}
  </section>;
}

function useRuntimeVersion(id: string, selected: boolean) {
  const [version, setVersion] = useState<string | null>(null);
  useEffect(() => {
    if (!selected) return;
    let alive = true;
    const timer = window.setTimeout(() => {
      void getAgentRuntimeVersion(id).then(value => { if (alive) setVersion(value); })
        .catch(() => { if (alive) setVersion(null); });
    }, 260);
    return () => { alive = false; window.clearTimeout(timer); };
  }, [selected, id]);
  return version;
}

// Read only the current Agent's native collections once its card settles.
function useNativeCounts(id: string, { hooks, agents }: AgentDeckProps["summary"]["extras"]) {
  type Counts = { id: string; hooks?: string; agents?: string };
  const [counts, setCounts] = useState<Counts>({ id });
  useEffect(() => {
    if (!hooks && !agents) return;
    let cancelled = false;
    function update(key: "hooks" | "agents", count?: number) {
      if (cancelled) return;
      const status = count == null ? "Unavailable" : count ? count + " linked" : "Not assigned";
      setCounts(previous => ({ ...(previous.id === id ? previous : { id }), [key]: status }));
    }
    const timer = window.setTimeout(() => {
      if (hooks) void listAgentHooks(id).then(items => update("hooks", items.length), () => update("hooks"));
      if (agents) void getAgentStartupAgentsState(id).then(state => update("agents", state.items.length), () => update("agents"));
    }, 240);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [id, hooks, agents]);
  return { hooks: counts.id === id && counts.hooks || "Loading…", agents: counts.id === id && counts.agents || "Loading…" };
}
