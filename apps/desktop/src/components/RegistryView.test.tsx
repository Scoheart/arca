import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { afterEach, expect, it, vi } from "vitest";
import type { InstallState } from "../hooks/useInstallState";
import type { RegistryEntry } from "../lib/types";
import { RegistryView } from "./RegistryView";
import { ToastProvider } from "./Toast";

const apiMocks = vi.hoisted(() => ({
  listMcpIconPreferences: vi.fn().mockResolvedValue({}),
  setMcpBuiltinIcon: vi.fn(),
  importMcpIconDialog: vi.fn(),
  resetMcpIcon: vi.fn(),
  listMcpTags: vi.fn().mockResolvedValue({}),
  setMcpTags: vi.fn().mockResolvedValue({}),
  setMcpTagsBatch: vi.fn().mockResolvedValue({}),
}));

vi.mock("../lib/api", async () => {
  const actual = await vi.importActual<typeof import("../lib/api")>("../lib/api");
  return { ...actual, ...apiMocks };
});

const source = await readFile(resolve(process.cwd(), "src/components/RegistryView.tsx"), "utf8");

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  apiMocks.listMcpIconPreferences.mockResolvedValue({});
  apiMocks.listMcpTags.mockResolvedValue({});
});

function registryState(overrides: Record<string, unknown> = {}) {
  return {
    entries: [],
    catalog: [],
    agents: [],
    installed: [],
    loading: false,
    registryError: null,
    agentsForServer: () => [],
    customKeys: new Set<string>(),
    sources: [],
    refreshRegistry: vi.fn().mockResolvedValue(undefined),
    rescan: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  } as unknown as InstallState;
}

it("maps MCP assets to the compact central index", () => {
  expect(source).toMatch(/className="arca-registry-workspace"/);
  expect(source).toMatch(/className="arca-asset-list arca-mcp-list"[\s\S]*?role="list"/);
  const row = source.slice(source.indexOf("function RegistryCard"), source.indexOf("function RegistryDetail"));
  expect(row).toMatch(/className="arca-asset-list-row arca-mcp-list-row"/);
  expect(row).toMatch(/arca-asset-list-identity/);
  expect(row).toMatch(/arca-(mcp-card|asset-list)-transport/);
  expect(row).toMatch(/arca-asset-list-source/);
  expect(row).toMatch(/transportOf\(entry\)\.toUpperCase\(\)/);
  expect(row).toMatch(/<McpAvatar[\s\S]*?assetKey=\{keyOf\(entry\)\}/);
  expect(row).toMatch(/centralAssets\.shadowed/);
  expect(row).not.toMatch(/<IconButton|<ResourceCard/);
});

it("renders only the selected category and keeps source management separate", async () => {
  const effective: RegistryEntry = {
    name: "brave-search",
    description: "Web search",
    tags: ["search"],
    config: { http: { type: "http", url: "https://mcp.example.test/search" } },
    origin: { kind: "manual" },
    source_url: "https://example.com/docs/brave-search",
    repo: "https://github.com/example/brave-search",
  };
  const shadowed: RegistryEntry = {
    name: "filesystem-old",
    description: "Older subscribed copy",
    tags: [],
    config: { stdio: { command: "npx", args: ["filesystem"] } },
    origin: { kind: "remote", source: "arca-picks" },
  };
  const state = registryState({
    entries: [effective],
    catalog: [
      { entry: effective, category: "custom", in_effect: true },
      { entry: shadowed, category: "builtin", in_effect: false },
    ],
    sources: [{
      id: "arca-picks",
      kind: "remote",
      category: "builtin",
      name: "Arca 精选",
      url: "https://raw.githubusercontent.com/Scoheart/mux/main/data/registry.json",
      path: null,
      format: "json",
      enabled: true,
      added_at: null,
      synced_at: null,
      server_count: 1,
      error: null,
      managed: false,
    }],
  });
  const user = userEvent.setup();

  render(
    <ToastProvider>
      <RegistryView state={state} onCreate={vi.fn()} />
    </ToastProvider>,
  );

  const list = screen.getByRole("list", { name: "MCP 资产" });
  expect(list).toHaveClass("arca-asset-list", "arca-mcp-list");
  expect(within(list).getAllByRole("listitem")).toHaveLength(2);
  expect(within(list).getByText("HTTP")).toBeVisible();
  expect(screen.queryByRole("button", { name: "粘贴配置" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "导出生效配置" })).toBeVisible();
  expect(screen.getByRole("button", { name: "添加 MCPs" })).toBeVisible();
  expect(screen.queryByRole("tablist", { name: "MCP 状态" })).not.toBeInTheDocument();
  expect(screen.getByRole("separator", { name: "调整侧边栏宽度" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "添加订阅" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "导入配置" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /全部 MCPs.*2/ })).toHaveAttribute("aria-pressed", "true");
  const sidebar = screen.getByRole("complementary");
  expect(within(sidebar).getByRole("button", { name: "brave-search" })).toBeVisible();
  expect(within(sidebar).getByRole("button", { name: "filesystem-old" })).toBeVisible();
  expect(screen.queryByRole("button", { name: /^Arca 精选/ })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "管理来源" }));
  const sources = screen.getByRole("dialog", { name: "管理来源" });
  expect(within(sources).getByText("Arca 精选")).toBeVisible();
  await user.click(within(sources).getByRole("button", { name: "关闭" }));
  await user.click(screen.getByRole("button", { name: /内置.*1/ }));
  expect(screen.getByRole("button", { name: /^打开 MCP filesystem-old 详情 ·/ })).toBeVisible();
  expect(within(list).getByText("STDIO")).toBeVisible();
  expect(within(list).getByText("被覆盖")).toBeVisible();
  expect(screen.queryByRole("button", { name: /^打开 MCP brave-search 详情 ·/ })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /自定义.*1/ }));

  await user.type(screen.getByPlaceholderText("搜索 MCPs"), "not-present");
  expect(screen.getByText("没有匹配项")).toBeVisible();
  expect(screen.getByText("调整搜索或标签筛选后重试。")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "清除筛选" }));
  expect(screen.getByRole("button", { name: /^打开 MCP brave-search 详情 ·/ })).toBeVisible();
  expect(screen.queryByRole("button", { name: /^打开 MCP filesystem-old 详情 ·/ })).not.toBeInTheDocument();
  await user.click(within(sidebar).getByRole("button", { name: "brave-search" }));
  const inspector = await screen.findByRole("dialog", { name: "资源详情" });
  expect(within(inspector).getByText("Web search")).toBeVisible();
  expect(within(inspector).getByText("https://mcp.example.test/search")).toBeVisible();
  expect(within(inspector).getByText("官方文档")).toBeVisible();
  expect(within(inspector).getByRole("button", { name: /官方文档|example\.com\/docs\/brave-search/ })).toBeVisible();
  expect(within(inspector).getByRole("button", { name: /GitHub|github\.com\/example\/brave-search/ })).toBeVisible();

  apiMocks.setMcpBuiltinIcon.mockResolvedValue({
    "brave-search::http": { kind: "builtin", value: "database" },
  });
  await user.click(within(inspector).getByRole("button", { name: /图标/ }));
  expect(screen.getByRole("dialog", { name: "选择 MCP 图标" })).toBeVisible();
  await user.click(screen.getByRole("button", { name: "选择内置图标：数据库" }));
  await waitFor(() => expect(apiMocks.setMcpBuiltinIcon).toHaveBeenCalledWith(
    "brave-search::http",
    "database",
  ));
  expect(document.querySelector('[data-mcp-icon="database"]')).not.toBeNull();
});

it("keeps MCP workspace actions visible through loading, error retry, and empty states", async () => {
  const user = userEvent.setup();
  const retry = vi.fn().mockResolvedValue(undefined);
  const loadingView = render(
    <ToastProvider>
      <RegistryView state={registryState({ loading: true })} onCreate={vi.fn()} />
    </ToastProvider>,
  );

  expect(screen.getByRole("status", { name: "正在读取 MCP…" })).toBeVisible();
  expect(screen.getByRole("button", { name: "添加 MCPs" })).toBeVisible();
  loadingView.unmount();

  const errorView = render(
    <ToastProvider>
      <RegistryView
        state={registryState({ registryError: "registry unavailable" })}
        onCreate={vi.fn()}
        onRetryLoad={retry}
      />
    </ToastProvider>,
  );
  expect(screen.getByText("读取 MCP 失败")).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "错误详情" }));
  expect(screen.getByText("registry unavailable")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "重试" }));
  expect(retry).toHaveBeenCalledTimes(1);
  errorView.unmount();

  render(
    <ToastProvider>
      <RegistryView state={registryState()} onCreate={vi.fn()} />
    </ToastProvider>,
  );
  expect(screen.getByText("暂无 MCP")).toBeVisible();
  expect(screen.queryByRole("button", { name: "加载内置 MCP" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /自定义.*0/ }));
  expect(screen.getByText("暂无自定义 MCP")).toBeVisible();
  expect(screen.getByText("添加订阅、导入配置或新建 MCP")).toBeVisible();
});

it("keeps mutations and redacted configuration in the Inspector", () => {
  const inspector = source.slice(source.indexOf("function RegistryDetail"));
  expect(source).toMatch(/redactSensitiveConfig\(entry\.config\)/);
  expect(inspector).toMatch(/navigator\.clipboard\.writeText/);
  expect(inspector).toMatch(/onEdit/);
  expect(inspector).toMatch(/onDelete/);
});

it("switches an editable MCP to the shared form inside the same Inspector shell", () => {
  expect(source).toMatch(/presentation="inspector"/);
  expect(source).toMatch(/setEditingDetail\(true\)/);
  expect(source).not.toMatch(/onEdit: \(name: string, transport: Transport\)/);
});

it("routes deletion through the central lifecycle planner", () => {
  expect(source).toMatch(/consumptionState\.planDelete/);
  expect(source).not.toMatch(/forgetEntry|deleteMcp|uninstall/);
});

it("uses catalog categories for filtering the MCP list", () => {
  expect(source).toMatch(/<McpSidebar[\s\S]*category=\{selectedCategory\}/);
  expect(source).toMatch(/grouped\[item.category\].push\(item\)/);
  expect(source).not.toMatch(/<ResourceTabs|statusFilter|statusCounts|MCP 状态/);
});

it("offers editing for source-owned MCPs while keeping deletion user-owned", () => {
  expect(source).toMatch(/Every catalog copy can be edited/);
  expect(source).toMatch(/onEdit=\{\s*consumptionState/);
  expect(source).toMatch(/const deletable = useCallback\(\(entry: RegistryEntry\) => isUserOwned\(entry\)/);
  expect(source).not.toMatch(/const editable = useCallback/);
});

it("filters the selected category by tag and updates MCP tags", async () => {
  const manualEntry: RegistryEntry = {
    name: "exa",
    description: "Exa search",
    tags: [],
    config: { http: { type: "http", url: "https://mcp.exa.ai/mcp" } },
    origin: { kind: "manual", source: "manual" },
  };
  const discoveredEntry: RegistryEntry = {
    name: "context7",
    description: "Docs lookup",
    tags: ["docs"],
    config: { stdio: { command: "npx", args: ["-y", "context7"] } },
    origin: { kind: "discovered", agent: "codex" },
  };
  apiMocks.listMcpTags.mockResolvedValue({
    "exa::http": ["搜索", "常用"],
  });
  apiMocks.setMcpTags.mockResolvedValue({
    "exa::http": ["搜索", "常用"],
    "context7::stdio": ["docs", "研发"],
  });
  apiMocks.setMcpTagsBatch.mockResolvedValue({
    "exa::http": ["搜索", "常用", "工具"],
    "context7::stdio": ["docs", "研发", "工具"],
  });

  const state = registryState({
    entries: [manualEntry, discoveredEntry],
    catalog: [
      { entry: manualEntry, category: "custom", in_effect: true },
      { entry: discoveredEntry, category: "custom", in_effect: true },
    ],
    sources: [
      {
        id: "manual",
        kind: "local",
        category: "custom",
        name: "手动添加",
        url: null,
        path: null,
        format: null,
        enabled: true,
        added_at: null,
        synced_at: null,
        server_count: 1,
        error: null,
        managed: true,
      },
      {
        id: "discovered",
        kind: "local",
        category: "custom",
        name: "自动探索",
        url: null,
        path: null,
        format: null,
        enabled: true,
        added_at: null,
        synced_at: null,
        server_count: 1,
        error: null,
        managed: true,
      },
    ],
  });
  const user = userEvent.setup();

  render(
    <ToastProvider>
      <RegistryView state={state} onCreate={vi.fn()} />
    </ToastProvider>,
  );

  // The two groups list assets. Tags live next to the search field.
  const sidebar = document.querySelector(".arca-workspace-sidebar") as HTMLElement;
  expect(within(sidebar).getByRole("button", { name: /内置.*0/ })).toBeVisible();
  expect(within(sidebar).getByRole("button", { name: /自定义.*2/ })).toBeVisible();
  expect(within(sidebar).queryByRole("button", { name: /手动添加/ })).not.toBeInTheDocument();
  expect(within(sidebar).queryByRole("button", { name: /自动探索/ })).not.toBeInTheDocument();

  const tagFilter = await screen.findByRole("combobox", { name: "按标签筛选" });
  expect(within(sidebar).queryByRole("combobox")).not.toBeInTheDocument();
  await user.click(tagFilter);
  expect(screen.getByRole("option", { name: "常用 · 1" })).toBeVisible();
  expect(screen.getByRole("option", { name: "docs · 1" })).toBeVisible();
  await user.click(screen.getByRole("option", { name: "搜索 · 1" }));
  expect(screen.getByRole("button", { name: /^打开 MCP exa 详情/ })).toBeVisible();
  expect(screen.queryByRole("button", { name: /^打开 MCP context7 详情/ })).not.toBeInTheDocument();

  await user.type(screen.getByPlaceholderText("搜索 MCPs"), "context7");
  expect(await screen.findByText("没有匹配项")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "清除筛选" }));
  await user.click(screen.getByRole("button", { name: /自定义.*2/ }));
  expect(screen.getByRole("button", { name: /^打开 MCP context7 详情/ })).toBeVisible();

  // Quick-tag button on a card opens McpTagPickerDialog and saves custom tags.
  await user.click(screen.getByRole("button", { name: "设置「context7」标签" }));
  const picker = screen.getByRole("dialog", { name: "设置 MCP 标签" });
  const tagInput = within(picker).getByRole("textbox", { name: "标签名称" });
  await user.type(tagInput, "研发");
  await waitFor(() => expect(tagInput).toHaveValue("研发"));
  await user.click(within(picker).getByRole("button", { name: "添加" }));
  await user.click(within(picker).getByRole("button", { name: "保存" }));
  await waitFor(() => expect(apiMocks.setMcpTags).toHaveBeenCalledWith(
    "context7::stdio",
    ["docs", "研发"],
  ));

  // Tag manager modal supports creating a new tag and batch-assigning MCPs.
  await user.click(screen.getByRole("button", { name: "管理标签" }));
  const manager = screen.getByRole("dialog", { name: "标签分类管理" });
  await user.type(within(manager).getByPlaceholderText("例如 工作、搜索、本地工具"), "工具");
  await user.click(within(manager).getByRole("button", { name: "全选当前" }));
  await user.click(within(manager).getByRole("button", { name: "保存" }));
  await waitFor(() => expect(apiMocks.setMcpTagsBatch).toHaveBeenCalledWith({
    "context7::stdio": ["docs", "研发", "工具"],
    "exa::http": ["搜索", "常用", "工具"],
  }));
});
