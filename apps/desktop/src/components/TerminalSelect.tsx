import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { usePreferenceRevision } from "../lib/preferenceObservation";
import { invoke } from "@tauri-apps/api/core";
import { FormSelect } from "./FormSelect";
import { formatError } from "../lib/format";
import { ToastNotice, useToast } from "./Toast";
import { TerminalIcon } from "./icons";
import terminalIcon from "../assets/terminals/terminal.png";
import ghosttyIcon from "../assets/terminals/ghostty.png";
import warpIcon from "../assets/terminals/warp.png";
const terminalIcons: Record<string, string> = { terminal: terminalIcon, ghostty: ghosttyIcon, warp: warpIcon };
function TerminalGlyph({ id }: { id: string }) {
  const src = terminalIcons[id];
  return src ? <img className="arca-terminal-icon" src={src} alt="" aria-hidden="true" draggable={false} />
    : <TerminalIcon className="arca-terminal-icon" />;
}
interface TerminalSettings { selected: string; open_mode: "tab" | "window"; options: { id: string; name: string; installed: boolean }[] }
export function TerminalSelect() {
  const { t } = useTranslation();
  const [settings, setSettings] = useState<TerminalSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const sharedRevision = usePreferenceRevision();
  const pending = useRef(false);
  const generation = useRef(0);
  const toast = useToast();
  useEffect(() => {
    let active = true;
    const request = ++generation.current;
    if (pending.current) return;
    setError("");
    void invoke<TerminalSettings>("get_terminal_settings").then((result) => { if (active && request === generation.current) setSettings(result); })
      .catch((error) => { if (active && request === generation.current) setError(formatError(error)); });
    return () => { active = false; };
  }, [revision, sharedRevision]);
  async function choose(update: { terminalId: string } | { openMode: string }) {
    if (pending.current || !settings || ("terminalId" in update ? update.terminalId === settings.selected : update.openMode === settings.open_mode)) return;
    pending.current = true;
    ++generation.current;
    setBusy(true); setError("");
    try {
      const result = await invoke<TerminalSettings>("set_terminal_preference", update);
      setSettings(result);
      if ("terminalId" in update) toast.show({ kind: "success", msg: t("desktop.terminalSelect.cLILaunchesWillUse", { value0: result.options.find((item) => item.id === result.selected)?.name ?? result.selected }) });
    } catch (error) { setError(formatError(error)); }
    finally { pending.current = false; setBusy(false); }
  }
  return <>
    <div className="arca-settings-row">
      <span className="arca-settings-label"><TerminalIcon className="w-4 h-4" />{t("desktop.terminalSelect.defaultTerminal")}</span>
      <div className="arca-terminal-select">
        {settings && <FormSelect ariaLabel={t("desktop.terminalSelect.defaultTerminal")} value={settings.selected} disabled={busy}
          triggerContent={<span className="arca-terminal-selection"><TerminalGlyph id={settings.selected} />
            <span>{settings.options.find((item) => item.id === settings.selected)?.name ?? settings.selected}</span></span>}
          options={settings.options.filter((item) => item.installed || item.id === settings.selected)
            .map((item) => ({ value: item.id, label: item.name + (item.installed ? "" : " " + t("desktop.terminalSelect.notInstalled")), icon: <TerminalGlyph id={item.id} /> }))}
          onChange={(terminalId) => void choose({ terminalId })} />}
        {!settings && !error && <span role="status">{t("desktop.terminalSelect.loading")}</span>}
      </div>
    </div>
    {settings && <div className="arca-settings-row">
      <span className="arca-settings-label">{t("desktop.terminalSelect.openIn")}</span>
      <div className="arca-terminal-select">
        <FormSelect ariaLabel={t("desktop.terminalSelect.openIn")} value={settings.open_mode} disabled={busy}
          options={[{ value: "tab", label: t("desktop.terminalSelect.tab") }, { value: "window", label: t("desktop.terminalSelect.window") }]}
          onChange={(openMode) => void choose({ openMode })} />
      </div>
    </div>}
    {error && <ToastNotice message={error} action={<button type="button" className="btn-ghost" onClick={() => setRevision((value) => value + 1)}>{t("desktop.terminalSelect.retry")}</button>} />}
  </>;
}
