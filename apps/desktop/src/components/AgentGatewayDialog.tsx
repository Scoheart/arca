import { useCallback, useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { DialogShell } from "./DialogShell";
import { NetworkIcon, RefreshIcon } from "./icons";
import { useToast } from "./Toast";
import "./AgentGatewayDialog.css";

type RemoteHost = {
  id: string; name: string; backend: string; enabled: boolean;
  status: string; available: boolean; active: number; clients: number;
};
type Pairing = { qr: boolean[][]; expiresAt: number; host: RemoteHost };
type Status = { transport: boolean; agents: RemoteHost[] };
const request = <T,>(op: string, host?: string) =>
  invoke<T>("agent_gateway", { op, host: host ?? null });

const states: Record<string, string> = {
  connected: "中继在线", connecting: "正在连接中继", disabled: "已停用",
  stopped: "已停止", error: "启动失败", errored: "连接异常",
};

// status.clients counts protocol streams, including the relay's own connection.
// Only the environment-scoped clients request measures registered devices.
function RegisteredDevices({ host, expiresAt }: { host: string; expiresAt?: number }) {
  const [count, setCount] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const [checking, setChecking] = useState(false);
  const check = useCallback(async () => {
    setChecking(true);
    try {
      const result = await request<{ count: number }>("clients", host);
      if (!Number.isSafeInteger(result.count) || result.count < 0) throw new Error();
      setCount(result.count);
      setFailed(false);
    } catch {
      setCount(null);
      setFailed(true);
    } finally {
      setChecking(false);
    }
  }, [host]);
  useEffect(() => {
    if (!expiresAt || checking || failed || (count !== null && count > 0)) return;
    const timer = window.setTimeout(() => {
      if (Date.now() < expiresAt * 1000) void check();
    }, count === null ? 5000 : 15000);
    return () => window.clearTimeout(timer);
  }, [expiresAt, checking, failed, count, check]);
  return <button type="button" className="btn-secondary" disabled={checking}
    title="查询此设备已登记的客户端数量，不会生成新的配对码"
    onClick={() => void check()}>
    {checking ? "查询中…" : failed ? "查询失败，重试" : count === null ? "检查配对" : `已配对 ${count} 台`}
  </button>;
}

function PairingCode({ pairing }: { pairing: Pairing }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const remaining = Math.max(0, Math.floor(pairing.expiresAt - now / 1000));
  if (!remaining) return <div className="agw-empty" role="status">{pairing.host.name} 的配对码已过期，请重新生成。</div>;
  const size = pairing.qr.length;
  return <div className="agw-pair">
    <svg role="img" aria-label="设备配对二维码" viewBox={`0 0 ${size} ${size}`} shapeRendering="crispEdges">
      <rect width={size} height={size} fill="white" />
      <path fill="black" d={pairing.qr.map((row, y) =>
        row.map((on, x) => on ? `M${x} ${y}h1v1h-1z` : "").join("")).join("")} />
    </svg>
    <strong>{pairing.host.name}</strong>
    <span>首次配对请用 ChatGPT 的 Codex「添加设备」或 iPhone 相机扫码。<br />已配对的手机请在 Codex 设备列表打开上方设备，无需重扫。</span>
    <small>有效期剩余 {remaining} 秒 · 请勿分享二维码</small>
  </div>;
}

export function AgentGatewayDialog({ onClose }: { onClose: () => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [offline, setOffline] = useState("");
  const [busy, setBusy] = useState("");
  const [pair, setPair] = useState<Pairing | null>(null);
  const { show } = useToast();
  const seq = useRef(0);
  const refresh = useCallback(async () => {
    const ticket = ++seq.current;
    try {
      const snapshot = await request<Status>("status");
      if (ticket === seq.current) { setStatus(snapshot); setOffline(""); }
    } catch (error) {
      const text = String(error);
      const summary = /command.*not found|unknown command/i.test(text) ? "请重启 Arca 开发版以载入新版设备接口。"
        : /响应无效/.test(text) ? "网关返回了无法识别的数据，请检查版本。"
        : /暂时不可用/.test(text) ? "本机网关未连接。请检查 Agent Gateway 是否已安装并运行。"
        : /not allowed|forbidden|denied/i.test(text) ? "当前窗口无权访问本机网关。"
        : "未能读取设备，请从 Arca 桌面应用打开此窗口。";
      if (ticket === seq.current) { setOffline(summary); setStatus(null); }
    }
  }, []);
  useEffect(() => {
    if (pair) return;
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => { ++seq.current; window.clearInterval(timer); };
  }, [pair, refresh]);
  async function change(host: RemoteHost, op: "enable" | "disable" | "pairView") {
    setBusy(host.id);
    try {
      if (op === "pairView") {
        const data = await request<Omit<Pairing,"host">>(op,host.id);
        setPair({ ...data, host });
      } else {
        await request(op,host.id);
        show({ kind:"success", msg: host.name + (op === "enable" ? " 已启用" : " 已停用") });
        await refresh();
      }
    } catch {
      show({ kind:"error", msg:"远程控制操作失败，请检查网关和 Codex 登录状态。" });
    } finally { setBusy(""); }
  }
  return <DialogShell kind="editor" size="md" title={pair ? "配对手机" : "远程控制"}
    className="agw-dialog" leading={<NetworkIcon className="w-5 h-5" />} busy={!!busy}
    subtitle={pair ? "在 ChatGPT 中连接这台 Mac" : "Agent Gateway · 管理这台 Mac 上的远控设备"}
    onClose={onClose}
    footerStart={pair ? <RegisteredDevices key={pair.host.id} host={pair.host.id} expiresAt={busy ? undefined : pair.expiresAt}/>
      : status ? <span className="agw-summary">{status.agents.filter(h => h.status==="connected").length} 台中继在线</span> : null}
    footerEnd={<>{pair
      ? <button type="button" className="btn-secondary" disabled={!!busy} onClick={() => void change(pair.host,"pairView")}><RefreshIcon className="w-4 h-4"/>重新生成</button>
      : <button type="button" className="btn-secondary" disabled={!!busy} onClick={() => void refresh()}><RefreshIcon className="w-4 h-4"/>刷新</button>}
      <button type="button" className="btn-primary" disabled={!!busy} onClick={() => pair ? setPair(null) : onClose()}>{pair ? "返回设备列表" : "完成"}</button></>}>
    {pair ? busy ? <div className="agw-empty" role="status">正在重新生成配对码…</div> : <PairingCode pairing={pair}/> : !status ?
      <div className="agw-empty">{offline || "正在读取设备…"}</div> :
      <div className="agw-list">{status.agents.map(h => <div key={h.id} className="agw-row">
        <i data-state={h.status} />
        <div className="agw-host"><strong title={h.name}>{h.name}</strong>
          <small>{h.available ? (states[h.status] || h.status) : "未找到运行程序"}{h.active ? ` · ${h.active} 项执行中` : ""}</small>
        </div>
        {h.enabled && h.status === "connected" && <RegisteredDevices host={h.id}/>}
        {h.enabled && <button type="button" className="btn-secondary" disabled={!!busy || h.status!=="connected"} onClick={() => void change(h,"pairView")}>配对</button>}
        <button type="button" className="btn-secondary" disabled={!!busy || !!h.active || (!h.enabled && !h.available)}
          onClick={() => void change(h,h.enabled ? "disable" : "enable")}>{busy===h.id ? "处理中…" : h.enabled ? "停用" : "启用"}</button>
      </div>)}</div>}
  </DialogShell>;
}
