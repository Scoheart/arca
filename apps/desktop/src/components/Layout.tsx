import { Menu } from "@base-ui/react/menu";
import "./WorkspaceBar.css";
import { isImeKey } from "./ImeInput";
import { RESOURCE_CATEGORIES } from "./resourcePresentation";
import { ReactNode, useEffect, useState } from "react";
import { getVersion } from "@tauri-apps/api/app";
import { useTranslation } from "react-i18next";
import type { AgentInfo, ProxySettings, View } from "../lib/types";
import {
  ChevronDownIcon,
  PlusIcon,
  DownloadIcon,
  LanguageIcon,
  MoonIcon,
  NetworkIcon,
  RefreshIcon,
  SunIcon,
  SlidersIcon,
  EditIcon,
} from "./icons";
import { applyTheme, getInitialTheme, type Theme } from "../lib/theme";
import { openLogFile } from "../lib/api";
import { formatError } from "../lib/format";
import { useLocale } from "../i18n/LocaleProvider";
import type { LocalePreference } from "../i18n";
import { useToast } from "./Toast";
import type { UpdaterState } from "../hooks/useUpdater";
import { AgentLauncherProvider } from "./AgentLauncherProvider";
import { AgentNavigation } from "./AgentNavigation";
import { DialogShell } from "./DialogShell";
import { FormSelect } from "./FormSelect";
import { TerminalSelect } from "./TerminalSelect";
import "./WorkspaceSettings.css";
import { FileEditorSelect } from "./FileEditorSelect";
import { AgentGatewayDialog } from "./AgentGatewayDialog";
import { ProxySettingsDialog } from "./ProxySettingsDialog";
import { MODAL_DIALOG_SELECTOR, pickerOptionLabels } from "./ui";
import { StartupSyncBar } from "./StartupSyncBar";
import type { StartupSyncState } from "../hooks/useStartupSync";

interface LayoutProps {
  children: ReactNode;
  agents: AgentInfo[];
  selectedAgentId: string;
  view: View;
  onSelectHome: () => void;
  onSelectRegistry: () => void;
  onSelectModels: () => void;
  onSelectSkills: () => void;
  onSelectStartupAgents?: () => void;
  onSelectSubagents: () => void;
  onSelectHooks: () => void;
  onSelectAgent: (id: string) => void;
  onAddAgent?: () => void;
  onRescan?: () => Promise<unknown> | void;
  updater?: UpdaterState;
  proxyUrl: string | null;
  proxySettingsLoading: boolean;
  onSaveProxy: (proxyUrl: string | null) => Promise<ProxySettings>;
  startupSync?: StartupSyncState;
}

export function Layout({
  children,
  agents,
  selectedAgentId,
  view,
  onSelectHome,
  onSelectRegistry,
  onSelectModels,
  onSelectStartupAgents,
  onSelectSkills,
  onSelectSubagents,
  onSelectHooks,
  onSelectAgent,
  onAddAgent,
  onRescan,
  updater,
  proxyUrl,
  proxySettingsLoading,
  onSaveProxy,
  startupSync,
}: LayoutProps) {
  const [rescanning, setRescanning] = useState(false);
  const [theme, setTheme] = useState<Theme>(getInitialTheme);
  const [version, setVersion] = useState("");
  const [gatewayOpen, setGatewayOpen] = useState(false);
  const [proxySettingsOpen, setProxySettingsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const toast = useToast();
  const { t } = useTranslation();
  const localeState = useLocale();
  const activeResource = RESOURCE_CATEGORIES.find((resource) => resource.view === view.kind);
  const workspaceLabel = activeResource
    ? t("desktop.layout.library", { value0: activeResource.label })
    : view.kind === "deck"
      ? "Agent hand"
      : view.kind === "agent"
      ? t("desktop.layout.workspace", { value0: pickerOptionLabels(agents).get(view.id) ?? view.id })
      : view.kind === "capture"
        ? t("desktop.layout.agentCaptureWorkspace")
        : view.kind === "traces" ? t("trace.title") : undefined;

  useEffect(() => {
    getVersion().then(setVersion).catch(() => {});
  }, []);

  useEffect(() => {
    const find = (event: KeyboardEvent) => {
      if (isImeKey(event) || event.altKey || !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "f") return;
      const modal = Array.from(document.querySelectorAll<HTMLElement>(MODAL_DIALOG_SELECTOR)).at(-1);
      const search = (modal ?? document.querySelector("main"))?.querySelector<HTMLInputElement>('input[type="search"]:not(:disabled)');
      if (!search || search.closest("[inert]")) return;
      event.preventDefault(); search.focus(); search.select();
    };
    document.addEventListener("keydown", find);
    return () => document.removeEventListener("keydown", find);
  }, []);

  const checkingUpdate = updater?.phase.kind === "checking";
  const handleCheckUpdate = async () => {
    if (!updater || checkingUpdate) return;
    const result = await updater.checkNow({ manual: true });
    // "available"/"error" both surface via the UpdateBanner; only the quiet
    // outcome needs feedback here.
    if (result === "latest") toast.show({ kind: "success", msg: t("layout.latest") });
  };

  const toggleTheme = () => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    setTheme(next);
    applyTheme(next);
  };

  const selectLocale = async (preference: LocalePreference) => {
    try {
      await localeState.setPreference(preference);
    } catch (error) {
      toast.show({
        kind: "error",
        msg: t("layout.languageSaveFailed", { error: formatError(error) }),
      });
    }
  };

  const handleRescan = async () => {
    if (!onRescan || rescanning) return;
    setRescanning(true);
    try {
      await onRescan();
    } finally {
      setRescanning(false);
    }
  };

  return (
    <AgentLauncherProvider><div className="flex flex-col h-full">
      <header className="workspace-bar">
        <button className="workspace-brand" type="button" onClick={onSelectHome} title="Agent home" aria-label="Arca home">
          <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true" fill="currentColor">
            <rect x="1.7" y="5.4" width="12.5" height="16.5" rx="3.2" transform="rotate(-16 8 13)" opacity=".34"/>
            <rect x="5.8" y="3.1" width="12.8" height="17.5" rx="3.2" transform="rotate(-4 12 12)" opacity=".64"/>
            <rect x="9.7" y="2.3" width="12.5" height="17.6" rx="3.4" transform="rotate(10 16 11)"/>
          </svg>
          Arca
        </button>
        <nav className="workspace-mode" aria-label="Workspace">
          <button type="button" aria-pressed={!activeResource} onClick={onSelectHome}>Agents</button>
          <Menu.Root modal={false}>
            <Menu.Trigger aria-pressed={Boolean(activeResource)} aria-label="Library">
              Library <ChevronDownIcon className="w-3 h-3"/>
            </Menu.Trigger>
            <Menu.Portal>
              <Menu.Positioner className="workspace-catalog" sideOffset={8} align="center">
                <Menu.Popup aria-label={t("desktop.layout.centralResources")}>
                  {RESOURCE_CATEGORIES.map(resource => <Menu.Item key={resource.id}
                    data-current={view.kind === resource.view || undefined}
                    onClick={{ models: onSelectModels, agents: onSelectStartupAgents, mcps: onSelectRegistry,
                      skills: onSelectSkills, subagents: onSelectSubagents, hooks: onSelectHooks }[resource.id]}>
                    <resource.Icon className="w-4 h-4" />
                    {resource.id === "agents" ? "Startup Agents" : resource.label}
                    {view.kind === resource.view && <span aria-hidden="true">✓</span>}
                  </Menu.Item>)}
                </Menu.Popup>
              </Menu.Positioner>
            </Menu.Portal>
          </Menu.Root>
        </nav>
        <div className="workspace-tools">
          <AgentNavigation compact agents={agents} selectedAgentId={view.kind === "agent" ? view.id : selectedAgentId || null}
            onSelectAgent={onSelectAgent} onAddAgent={onAddAgent} />
          {onAddAgent && <button type="button" aria-label="Add Agent" title="Add Agent" onClick={onAddAgent}>
            <PlusIcon className="w-5 h-5"/>
          </button>}
          <button type="button" aria-label="Settings" title="Settings" aria-haspopup="dialog"
            aria-expanded={settingsOpen} onClick={() => setSettingsOpen(true)}>
            <SlidersIcon className="w-5 h-5" />
            {updater?.phase.kind === "available" && <span className="arca-settings-update-dot" aria-label="Update available" />}
          </button>
        </div>
      </header>

      {startupSync && <StartupSyncBar state={startupSync} />}

      <main aria-label={workspaceLabel} className="flex-1 min-h-0 overflow-hidden">
        {children}
      </main>

      {gatewayOpen && <AgentGatewayDialog onClose={() => setGatewayOpen(false)} />}
      {settingsOpen && !gatewayOpen && !proxySettingsOpen && (
        <DialogShell kind="editor" size="sm" title="设置" className="arca-workspace-settings" leading={<SlidersIcon className="w-5 h-5" />}
          onClose={() => setSettingsOpen(false)}>
          <div className="arca-settings-section">
            <div className="arca-settings-row"><span className="arca-settings-label"><EditIcon className="w-4 h-4" />{t("fileEditor.label")}</span><FileEditorSelect showLabel /></div>
            <TerminalSelect />
          </div>
          <div className="arca-settings-section">
            <div className="arca-settings-row"><span className="arca-settings-label"><SunIcon className="w-4 h-4" />外观</span>
              <div className="arca-seg"><button type="button" className="arca-seg-item" data-active={theme === "light" || undefined} aria-label={t("layout.lightTheme")} aria-pressed={theme === "light"} onClick={() => { if (theme !== "light") toggleTheme(); }}><SunIcon className="w-4 h-4" /></button>
                <button type="button" className="arca-seg-item" data-active={theme === "dark" || undefined} aria-label={t("layout.darkTheme")} aria-pressed={theme === "dark"} onClick={() => { if (theme !== "dark") toggleTheme(); }}><MoonIcon className="w-4 h-4" /></button></div>
            </div>
            <div className="arca-settings-row"><span className="arca-settings-label"><LanguageIcon className="w-4 h-4" />{t("layout.language")}</span>
              <FormSelect ariaLabel={t("layout.language")} value={localeState.preference ?? "system"} disabled={localeState.saving}
                options={[{ value: "system", label: t("layout.followSystem") }, { value: "zh-CN", label: t("layout.simplifiedChinese") }, { value: "en-US", label: t("layout.english") }]}
                onChange={(value) => void selectLocale(value === "system" ? null : value as LocalePreference)} />
            </div>
            <div className="arca-settings-row"><span className="arca-settings-label"><NetworkIcon className="w-4 h-4" />远程控制</span>
              <button type="button" className="arca-settings-value" onClick={() => setGatewayOpen(true)}>管理设备<span aria-hidden="true">›</span></button>
            </div>
            <div className="arca-settings-row"><span className="arca-settings-label"><NetworkIcon className="w-4 h-4" />{t("layout.networkProxy")}</span>
              <button type="button" className="arca-settings-value" disabled={proxySettingsLoading} onClick={() => setProxySettingsOpen(true)}><span className="arca-settings-status" data-active={Boolean(proxyUrl)} />{proxyUrl ? "已配置" : "未配置"}<span aria-hidden="true">›</span></button>
            </div>
          </div>
          <div className="arca-settings-section">
            <button type="button" className="arca-settings-action"
              onClick={() => void openLogFile("dir").catch((error) => toast.show({ kind: "error", msg: "无法打开日志目录", details: error }))}>
              <EditIcon className="w-4 h-4" /><span>{t("layout.openLogs", { defaultValue: "打开运行日志" })}</span><small>~/.arca/logs</small></button>
            {onRescan && <button type="button" className="arca-settings-action" disabled={rescanning}
              onClick={() => void handleRescan().catch((error) => toast.show({ kind: "error", msg: t("notifications.rescanFailed"), details: error }))}>
              <RefreshIcon className="w-4 h-4" /><span>{rescanning ? t("layout.scanning") : t("layout.rescan")}</span></button>}
            <button type="button" className="arca-settings-action" disabled={!updater || checkingUpdate} onClick={() => { setSettingsOpen(false); void handleCheckUpdate(); }}>
              <DownloadIcon className="w-4 h-4" /><span>{checkingUpdate ? t("layout.checking") : t("layout.checkUpdate")}</span><small>{version && `v${version}`}</small></button>
          </div>
        </DialogShell>
      )}

      {proxySettingsOpen && (
        <ProxySettingsDialog
          proxyUrl={proxyUrl}
          onClose={() => setProxySettingsOpen(false)}
          onSave={onSaveProxy}
        />
      )}
    </div></AgentLauncherProvider>
  );
}
