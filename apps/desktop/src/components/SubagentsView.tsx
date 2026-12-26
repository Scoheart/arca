import { DefinitionEntry } from "./Library";
import { useEffect, useMemo, useState } from "react";
import type { SubagentDefinition, ResourceNavigationIntent } from "../lib/types";
import * as api from "../lib/api";
import { useToast } from "./Toast";
import { formatError } from "../lib/format";
import { consumersForAsset } from "../lib/consumption";
import type { ConsumptionState } from "../hooks/useConsumptionState";
import { ResourceIcon } from "./resourcePresentation";
import {
  BrainIcon,
  CopyIcon,
  EditIcon,
  LayersIcon,
  PlusIcon,
  SparklesIcon,
  SubagentMarkIcon,
  TrashIcon,
} from "./icons";
import { Avatar } from "./ui";
import { SubagentEditorDialog } from "./SubagentEditorDialog";
import { ReviewDialog } from "./ReviewDialog";
import {
  InspectorField,
  InspectorMetric,
  InspectorMetrics,
  ResourceEmpty,
  ResourceGrid,
  ResourceInspector,
  ResourceWorkspace,
  SidebarItem,
  SidebarSection,
  WorkspaceSidebar,
} from "./ResourceWorkspace";

interface SubagentsViewProps {
  consumptionState: ConsumptionState;
  intent?: Extract<ResourceNavigationIntent, { domain: "subagent" }>;
  onIntentConsumed?(id: number): void;
  onOpenAgent?(id: string): void;
}

export function SubagentsView({
  consumptionState,
  intent,
  onIntentConsumed,
  onOpenAgent,
}: SubagentsViewProps) {
  const toast = useToast();
  const [subagents, setSubagents] = useState<SubagentDefinition[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "readonly">("all");
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingSubagent, setEditingSubagent] = useState<SubagentDefinition | null>(null);
  const [deletingSubagent, setDeletingSubagent] = useState<SubagentDefinition | null>(null);
  const [deleting, setDeleting] = useState(false);

  const loadSubagents = async () => {
    setLoading(true);
    try {
      const list = await api.listSubagents();
      setSubagents(list);
    } catch (err) {
      toast.show({ kind: "error", msg: `读取 Subagents 失败: ${formatError(err)}` });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadSubagents();
  }, []);

  // Handle navigation intents
  useEffect(() => {
    if (!intent) return;
    if (intent.kind === "create") {
      setEditingSubagent(null);
      setEditorOpen(true);
    } else if (intent.kind === "detail" && intent.name) {
      setSelectedName(intent.name);
    }
    onIntentConsumed?.(intent.id);
  }, [intent, onIntentConsumed]);

  const filteredSubagents = useMemo(() => {
    const q = query.trim().toLowerCase();
    return subagents.filter((s) => {
      if (filter === "readonly" && !s.readonly) return false;
      if (!q) return true;
      return (
        s.name.toLowerCase().includes(q) ||
        s.display_name.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.system_prompt.toLowerCase().includes(q)
      );
    });
  }, [subagents, query, filter]);

  const selectedSubagent = useMemo(() => {
    if (!selectedName) return null;
    return subagents.find((s) => s.name === selectedName) ?? null;
  }, [subagents, selectedName]);

  const existingNames = useMemo(() => new Set(subagents.map((s) => s.name)), [subagents]);

  const handleSave = async (definition: SubagentDefinition) => {
    await api.saveSubagent(definition);
    toast.show({
      kind: "success",
      msg: `Subagent "${definition.display_name || definition.name}" 已保存`,
    });
    await loadSubagents();
    setSelectedName(definition.name);
    void consumptionState.refresh();
  };

  const handleDelete = async () => {
    if (!deletingSubagent) return;
    setDeleting(true);
    try {
      await api.deleteSubagent(deletingSubagent.name);
      toast.show({
        kind: "success",
        msg: `Subagent "${deletingSubagent.display_name || deletingSubagent.name}" 已删除`,
      });
      setDeletingSubagent(null);
      if (selectedName === deletingSubagent.name) {
        setSelectedName(null);
      }
      await loadSubagents();
      void consumptionState.refresh();
    } catch (err) {
      toast.show({ kind: "error", msg: `删除失败: ${formatError(err)}` });
    } finally {
      setDeleting(false);
    }
  };

  const handleCopyPrompt = async (prompt: string) => {
    try {
      await navigator.clipboard.writeText(prompt);
      toast.show({ kind: "success", msg: "系统提示词已复制到剪贴板" });
    } catch {
      toast.show({ kind: "error", msg: "复制失败" });
    }
  };

  const activeConsumers = useMemo(() => {
    if (!selectedSubagent) return [];
    return consumersForAsset(consumptionState.inventory, {
      domain: "subagent",
      name: selectedSubagent.name,
    });
  }, [consumptionState.inventory, selectedSubagent]);

  return (
    <>
      <ResourceWorkspace
        sidebar={
          <WorkspaceSidebar
            title="Subagents"
            count={subagents.length}
            actions={
              <button
                className="btn-primary"
                type="button"
                onClick={() => {
                  setEditingSubagent(null);
                  setEditorOpen(true);
                }}
              >
                <PlusIcon className="w-4 h-4" />
                <span>New subagent</span>
              </button>
            }
          >
            <SidebarSection title="Access">
              <SidebarItem
                active={filter === "all"}
                icon={<ResourceIcon domain="subagent" className="w-3.5 h-3.5" />}
                label="All Subagents"
                count={subagents.length}
                onClick={() => setFilter("all")}
              />
              <SidebarItem
                active={filter === "readonly"}
                icon={<SparklesIcon className="w-3.5 h-3.5" />}
                label="只读沙盒"
                count={subagents.filter((s) => s.readonly).length}
                onClick={() => setFilter("readonly")}
              />
            </SidebarSection>
          </WorkspaceSidebar>
        }
        query={query}
        onQueryChange={setQuery}
        searchPlaceholder="Search Subagents…"
        listLabel="Subagents"
        resultCount={filteredSubagents.length}
        inspector={
          selectedSubagent ? (
            <ResourceInspector
              avatar={<Avatar seed={selectedSubagent.name} kind="subagent" size={40} />}
              title={selectedSubagent.display_name || selectedSubagent.name}
              subtitle={selectedSubagent.name}
              onClose={() => setSelectedName(null)}
              footerStart={
                <button type="button" className="arca-btn-soft-danger" onClick={() => setDeletingSubagent(selectedSubagent)}>
                  <TrashIcon className="w-3.5 h-3.5" />
                  <span>删除</span>
                </button>
              }
              footer={
                <button type="button" className="btn-primary" onClick={() => {
                  setEditingSubagent(selectedSubagent);
                  setEditorOpen(true);
                }}>
                  <EditIcon className="w-3.5 h-3.5" />
                  <span>编辑</span>
                </button>
              }
            >
              <InspectorMetrics>
                <InspectorMetric
                  icon={<BrainIcon className="w-4 h-4" />}
                  label="偏好模型"
                  value={selectedSubagent.model || "inherit"}
                />
                <InspectorMetric
                  icon={<SparklesIcon className="w-4 h-4" />}
                  label="运行权限"
                  value={selectedSubagent.readonly ? "只读沙盒" : "标准读写"}
                />
                <InspectorMetric
                  icon={<LayersIcon className="w-4 h-4" />}
                  label="衍生权限"
                  value={selectedSubagent.allow_subagents ? "允许" : "禁止"}
                />
                {activeConsumers.length > 0 && <InspectorMetric
                  icon={<SubagentMarkIcon className="w-4 h-4" />}
                  label="宿主投射"
                  value={`${activeConsumers.length} 个`}
                />}
              </InspectorMetrics>

              {selectedSubagent.description && (
                <InspectorField label="角色描述">
                  <p className="text-sm text-foreground leading-relaxed">
                    {selectedSubagent.description}
                  </p>
                </InspectorField>
              )}

              {activeConsumers.length > 0 && <InspectorField label="Linked agents">
                <div className="flex flex-wrap gap-2">
                    {activeConsumers.map((c) => (
                      <button
                        key={c.agent_id}
                        type="button"
                        className="arca-badge cursor-pointer hover:bg-subtle flex items-center gap-1.5 py-1 px-2.5"
                        onClick={() => onOpenAgent?.(c.agent_id)}
                        title={`在 ${c.agent_id} 中查看`}
                      >
                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                        <span className="font-medium text-xs">{c.agent_id}</span>
                        <span className="text-[10px] text-muted capitalize">({c.status})</span>
                      </button>
                    ))}
                  </div>
              </InspectorField>}

              {selectedSubagent.tools && selectedSubagent.tools.length > 0 && (
                <InspectorField label="允许调用的工具 (Tool Whitelist)">
                  <div className="flex flex-wrap gap-1.5">
                    {selectedSubagent.tools.map((tool) => (
                      <span key={tool} className="arca-badge font-mono text-xs">
                        {tool}
                      </span>
                    ))}
                  </div>
                </InspectorField>
              )}

              {selectedSubagent.mcp_dependencies && selectedSubagent.mcp_dependencies.length > 0 && (
                <InspectorField label="依赖的 MCP 服务">
                  <div className="flex flex-wrap gap-1.5">
                    {selectedSubagent.mcp_dependencies.map((dep) => (
                      <span key={dep} className="arca-badge text-xs arca-neutral-dependency-badge">
                        {dep}
                      </span>
                    ))}
                  </div>
                </InspectorField>
              )}

              <InspectorField
                label="系统提示词 (System Prompt Instructions)"
                action={
                  <button
                    type="button"
                    className="btn-secondary text-xs flex items-center gap-1 py-0.5 px-2"
                    onClick={() => handleCopyPrompt(selectedSubagent.system_prompt)}
                  >
                    <CopyIcon className="w-3 h-3" />
                    <span>复制</span>
                  </button>
                }
              >
                <pre className="p-3 bg-subtle rounded-md text-xs font-mono whitespace-pre-wrap break-words max-h-96 overflow-y-auto leading-relaxed border border-subtle">
                  {selectedSubagent.system_prompt}
                </pre>
              </InspectorField>
            </ResourceInspector>
          ) : undefined
        }
        onInspectorClose={() => setSelectedName(null)}
      >
        {loading && subagents.length === 0 ? (
          <div className="p-8 text-center text-sm text-muted">正在加载 Subagents…</div>
        ) : filteredSubagents.length === 0 ? (
          <ResourceEmpty
            icon={<SubagentMarkIcon className="w-8 h-8" />}
            title={query || filter !== "all" ? "No matches" : "No subagents yet"}
            detail={query || filter !== "all" ? "Try another search or clear the filters." : "Create a reusable specialist with its own prompt, model and tools."}
            action={query || filter !== "all" ? (
              <button type="button" className="btn-secondary" onClick={() => { setQuery(""); setFilter("all"); }}>Clear filters</button>
            ) : undefined}
          />
        ) : (
          <ResourceGrid>
            {filteredSubagents.map(item => <DefinitionEntry key={item.name}
              title={item.display_name || item.name} caption={item.description || item.name}
              icon={<Avatar seed={item.name} kind="subagent" size={30} />} meta={[item.model, item.readonly && "Read only", item.allow_subagents && "Can delegate"].filter(Boolean).join(" · ")}
              selected={selectedSubagent?.name === item.name}
              onOpen={() => setSelectedName(item.name)}
              onRemove={() => setDeletingSubagent(item)} />)}
          </ResourceGrid>
        )}
      </ResourceWorkspace>

      {editorOpen && (
        <SubagentEditorDialog
          subagent={editingSubagent}
          existingNames={existingNames}
          onSave={handleSave}
          onClose={() => {
            setEditorOpen(false);
            setEditingSubagent(null);
          }}
        />
      )}

      {deletingSubagent && (
        <ReviewDialog
          title={`删除 Subagent · ${deletingSubagent.display_name || deletingSubagent.name}`}
          subtitle={`确定要彻底删除 "${deletingSubagent.name}" 吗？`}
          confirmLabel={deleting ? "删除中…" : "确认删除"}
          onConfirm={handleDelete}
          onClose={() => setDeletingSubagent(null)}
        >
          <div className="p-4 bg-rose-500/10 border border-rose-500/20 rounded-md text-sm text-rose-400 space-y-2">
            <p className="font-semibold">⚠️ 该操作将删除 Arca 中央存储，并同步卸载所有关联 Agent 上的实体文件：</p>
            <ul className="list-disc list-inside text-xs space-y-1">
              <li>中央资产库: ~/.arca/assets/subagents/{deletingSubagent.name}.json</li>
              <li>Claude Code: ~/.claude/agents/{deletingSubagent.name}.md (如已投射)</li>
              <li>Antigravity: ~/.gemini/config/subagents/{deletingSubagent.name}.json (如已投射)</li>
            </ul>
          </div>
        </ReviewDialog>
      )}
    </>
  );
}
