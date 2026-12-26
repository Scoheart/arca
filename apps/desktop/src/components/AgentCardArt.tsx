import { memo, useId, useLayoutEffect, useRef, useState } from "react";
import { markRelief, reliefSize } from "./markRelief";
import geminiSvg from "../assets/agents/gemini.svg?raw";
import { cardArtwork, geminiContour, type Motif } from "./cardArtwork";

function lines(count: number, draw: (t: number, i: number) => React.ReactNode) {
  return Array.from({ length: count }, (_, i) => draw(i / (count - 1), i));
}

// Static vector paths are shared by all cards. Only the enclosing surface
// translates and crossfades as the hand moves.
const artwork = {
  silk: lines(39, (t, i) => {
    const wave = Math.sin(t * Math.PI);
    const path = [
      "M", 172 + t * 195, -23,
      "C", 210 + 170 * t, 99 + wave * 21,
      361 - 92 * t, 38 + 36 * t, 435 - t * 142 - 28 * wave, 124 + 158 * t,
      "q", 74 - 50 * t - 28 * wave, 86 + 122 * t, 12 + 68 * t, 210,
    ].join(" ");
    return <path key={i} d={path} opacity={.31 + .42 * wave} strokeWidth={i % 6 === 0 ? .95 : .62}/>;
  }),
  sunburst: lines(16, (_, i) =>
    <g key={i} transform={"rotate(" + i * 22.5 + " 334 91)"}>
      <path d="M348 91 Q401 83 598 4 L601 77 Q407 95 348 91Z"
        stroke="none" fill="white" fillOpacity={i % 3 ? .08 : .16}/>
      <path d="M348 91 Q401 83 598 4 M355 91 Q416 86 599 27 M365 91 Q439 86 600 51"
        strokeWidth={.95} opacity={.67}/>
    </g>),
  weave: lines(6, (_, i) =>
    <g key={i} transform={"rotate(" + i * 60 + " 337 101)"}>
      {lines(8, (t, j) => <path key={j}
        d={"M 337 72 C " + (394 + 43*t) + " 39 " + (339 + 36*t) + " " + (-13 - 64*t) + " " + (285 - 31*t) + " " + (11 - 42*t) + " S 212 84 188 121"}
        strokeWidth={j === 0 ? 1.4 : .72} opacity={.92 - t * .57}/>)}
    </g>),
  facets: <>
    <g stroke="none" fill="white">
      <path d="M170 -32 351 125 276 253Z" opacity=".09"/>
      <path d="M170 -32 351 125 483 -38Z" opacity=".19"/>
      <path d="M351 125 510 194 276 253Z" opacity=".13"/>
    </g>
    {lines(20, (t, i) => <path key={i}
      d={["M", 163 + t * 120, -38, "L", 351 - t * 60, 125 - t * 3, "L", 494 - t * 83, -45,
        "M", 351 - t * 60, 125 - t * 3, "L", 258 + 50*t, 288].join(" ")}
      opacity={.82 - t * .7} strokeWidth={i === 0 ? 1.25 : .66}/>)}
    <path d="M351 125 495 187 M276 253 170 -32" opacity=".65"/>
  </>,
  frames: lines(23, (t, i) => {
    const size = 40 + t * 231;
    return <rect key={i} x={334 - size/2} y={97 - size/2} width={size} height={size}
      rx={5 + 24*t} transform={"rotate(" + (t*t*53 - 8) + " 334 97)"}
      strokeWidth={i % 6 === 0 ? 1.5 : .82} opacity={.94 - t*.52}
      fill="white" fillOpacity={i % 6 === 0 ? .044 : 0}/>;
  }),
  pixels: <g transform="translate(192 -44) skewY(-14)">
    {lines(14, (t, i) => lines(20, (_, j) => {
      const alpha = Math.sin(j*.39 + Math.cos(t*6)*1.95) * .5 + .5;
      const size = 2 + alpha * 13;
      return <rect key={i + "-" + j} x={i*19 - size/2} y={j*19 - size/2}
        width={size} height={size} rx={size*.14} stroke="white" strokeOpacity={alpha*.32}
        fill="white" fillOpacity={alpha * (.07 + (i+j)%4*.048)}/>;
    }))}
  </g>,
  spark: lines(25, (t, i) => {
    const size = 12 + 144*t;
    return <path key={i} d="M0 -1 C.09 -.29 .26 -.09 1 0 C.26 .09 .09 .29 0 1 C-.09 .29 -.26 .09 -1 0 C-.26 -.09 -.09 -.29 0 -1Z"
      transform={"translate(327 93) rotate(" + (t*t*26) + ") scale(" + size + ")"}
      vectorEffect="non-scaling-stroke" opacity={1 - t * .65} strokeWidth={i === 0 ? 1.6 : .8}/>;
  }),
  tide: lines(37, (t, i) => <path key={i}
    d={["M", 101, 100 + t*166, "C", 304, 287 - t*141, 248 + t*51, 31 - t*102, 361, 59 + t*98,
      "S", 470, 46 + t*92, 525, -60].join(" ")}
    strokeWidth={i % 7 === 0 ? 1.32 : .78} opacity={.42 + .4*Math.sin(t*Math.PI)}/>),
  orbit: lines(30, (t, i) => <ellipse key={i} cx="334" cy="99" rx={49 + t*87} ry={97 - t*67}
    transform={"rotate(" + (t*147 - 57) + " 334 99)"}
    opacity={.84 - .52*t} strokeWidth={i % 7 === 0 ? 1.15 : .72}/>),
} satisfies Record<Motif, React.ReactNode>;

const starPath = geminiContour(geminiSvg);

// Trace the six vertices of the bolt inside the 128px macOS icon. Its white
// rounded-square backplate and drop shadow are not part of the symbol.
const boltPath = "M75.5 24 38.5 70.5H59L52 105 88.5 58.5H69Z";

function VectorRelief({ path, bolt = false }: { path: string; bolt?: boolean }) {
  const id = useId().replace(/:/g, "");
  const center = bolt ? "64 64" : "148 149";
  const origin = bolt ? "-64 -64" : "-148 -149";
  return <svg className={bolt ? "hand-star hand-bolt" : "hand-star"} aria-hidden="true"
    viewBox={bolt ? "36 22 55 85" : "0 0 296 298"}>
    <defs>
      <linearGradient id={id+"edge"} x1=".1" y1=".05" x2=".86" y2=".96">
        <stop stopColor="#fff" stopOpacity=".53"/>
        <stop offset=".32" stopColor="#fff" stopOpacity=".98"/>
        <stop offset=".63" stopColor={bolt ? "#ffe5a0" : "#cae6ff"} stopOpacity=".66"/>
        <stop offset="1" stopColor="white" stopOpacity=".96"/>
      </linearGradient>
      <linearGradient id={id+"face"} x1=".08" y1=".16" x2=".89" y2=".84">
        <stop stopColor={bolt ? "#fff1a6" : "#ffcdc0"} stopOpacity=".35"/>
        <stop offset=".36" stopColor="white" stopOpacity=".32"/>
        <stop offset=".58" stopColor={bolt ? "#fffac6" : "#deeeff"} stopOpacity=".06"/>
        <stop offset=".93" stopColor={bolt ? "#ffbf69" : "#9dffe0"} stopOpacity=".24"/>
      </linearGradient>
    </defs>
    <g stroke="white" fill="none">
      {[1.41, 1.245, 1.11].map((scale, i) => <path d={path} key={scale} strokeWidth={bolt ? .43 : 1.25}
        opacity={[.12,.24,.41][i]} transform={"translate("+center+") scale("+scale+") translate("+origin+")"}/>)}
    </g>
    <path d={path} stroke={"url(#"+id+"edge)"} strokeWidth={bolt ? .72 : 2.15} fill={"url(#"+id+"face)"}/>
  </svg>;
}

interface ArtProps { logo: string; image: HTMLImageElement | null }

export const AgentCardArt = memo(function AgentCardArt(props: ArtProps) {
  if (props.logo === "gemini" && starPath) return <VectorRelief path={starPath}/>;
  if (props.logo === "boltai") return <VectorRelief path={boltPath} bolt/>;
  return <LogoRelief {...props}/>;
});

function LogoRelief({ logo, image }: ArtProps) {
  const id = useId().replace(/:/g, "");
  const { motif, tilt } = cardArtwork(logo);
  const [fallback, setFallback] = useState(false);
  const layer = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const node = layer.current;
    const ctx = node?.getContext("2d");
    if (!node || !ctx) { setFallback(true); return; }
    const relief = image && markRelief(image, logo);
    ctx.clearRect(0, 0, reliefSize, reliefSize);
    if (relief) {
      node.dataset.detailed = relief.dataset.detailed;
      ctx.drawImage(relief, 0, 0);
    }
    setFallback(!relief);
  }, [image, logo]);

  return <>
    <canvas hidden={fallback} aria-hidden="true" className="hand-relief" ref={layer} width={reliefSize} height={reliefSize}
      style={{ rotate: (tilt * .6 - 8) + "deg" }}/>
    {fallback && <svg className="hand-art" viewBox="0 0 400 240" preserveAspectRatio="none" aria-hidden="true">
    <defs>
      <linearGradient id={id} gradientUnits="userSpaceOnUse" x1="208" x2="429" y1="20" y2="146">
        <stop stopColor="white" stopOpacity=".08"/>
        <stop offset=".36" stopColor="white" stopOpacity=".68"/>
        <stop offset=".62" stopColor="white" stopOpacity=".28"/>
        <stop offset=".86" stopColor="white" stopOpacity=".85"/>
        <stop offset="1" stopColor="white" stopOpacity=".25"/>
      </linearGradient>
    </defs>
    <g className="hand-pattern">
      <g transform={"rotate(" + tilt + " 332 100)"} stroke={"url(#" + id + ")"} fill="none" strokeWidth=".8">
        {artwork[motif]}
      </g>
    </g>
    </svg>}
  </>;
}
