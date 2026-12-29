<script setup lang="ts">
import { computed } from "vue";
import { withBase } from "vitepress";
import reference from "../../reference.json";
const props = defineProps<{ lang?: "zh" | "en" }>();
const en = computed(() => props.lang === "en");
const prefix = computed(() => en.value ? '/en/guide/' : '/guide/');
const rows = computed(() => en.value ? [
  { title: 'One connection. Several Agents.', desc: 'Create a Provider once, add Models, and choose which compatible Agents use them. Account portals and protocol paths stay visible and editable.', href: 'models', cta: 'Models & Providers', image: 'provider' },
  { title: 'A Skill library with clear sources.', desc: 'Download or import one central copy. Browse by source, read three-line descriptions, and open consumers through their Agent icons.', href: 'skills', cta: 'Manage Skills', image: 'skills' },
  { title: 'Tools in their native configuration.', desc: 'Add, paste, import, or subscribe to MCPs. Assign from the central library while preserving each Agent’s unrelated settings.', href: 'desktop', cta: 'Desktop guide', image: 'mcps' },
] : [
  { title: '一份连接，交给多个 Agent。', desc: '创建 Provider、添加模型，再选择兼容 Agent。服务商入口、模型列表与协议路径直接展示，随时可以编辑。', href: 'models', cta: 'Models 与 Providers', image: 'provider' },
  { title: '每个 Skill，都能找到来源。', desc: '下载或导入一份中央副本。左侧按来源浏览，卡片展示三行简介，Agent 图标直接连接到使用它的客户端。', href: 'skills', cta: '管理 Skills', image: 'skills' },
  { title: '让工具进入原生配置。', desc: '添加、粘贴、导入或订阅 MCPs，再从中央库分配给 Agent。原生格式由 Agent Gateway 适配，无关设置继续保留。', href: 'desktop', cta: '桌面 App 指南', image: 'mcps' },
]);
</script>

<template>
  <div class="gateway-home">
    <section id="product-demo" class="gateway-product-demo" aria-labelledby="demo-title">
      <div class="gateway-product-demo__meta"><span>v{{ reference.version }} · macOS Apple Silicon</span><a :href="withBase(prefix + 'agents')">{{ reference.agents.length }} {{ en ? 'audited Agents' : '个核验 Agent' }} →</a></div>
      <h2 id="demo-title">{{ en ? 'Your Agent assets. One library.' : 'Agent 资产，一个库。' }}</h2>
      <p>{{ en ? 'Models, MCPs, Skills, and an Agent picker — in one desktop workspace.' : 'Models、MCPs、Skills 与 Agent 选择器，都在同一个桌面工作区。' }}</p>
      <div class="gateway-asset-map" :aria-label="en ? 'Asset management diagram' : '资产管理流程图'">
        <div class="gateway-asset-map__library"><span>Models</span><span>MCPs</span><span>Skills</span></div>
        <div class="gateway-asset-map__arrow" aria-hidden="true">↓</div>
        <strong>{{ en ? 'Your Agents' : '你的 Agents' }}</strong>
        <small>{{ en ? 'Create once. Assign where needed.' : '创建一次，按需分配。' }}</small>
      </div>
    </section>
    <section class="gateway-story">
      <header class="gateway-story__header" data-reveal><h2 class="gateway-story__heading">{{ en ? 'Configure once. Choose where it goes.' : '配置一次，决定交给谁。' }}</h2></header>
      <article v-for="(row, i) in rows" :key="row.href" class="gateway-row" :class="{ 'is-reverse': i % 2 === 1 }" data-reveal>
        <div class="gateway-row__visual gateway-asset-map gateway-asset-map--compact">
          <span class="gateway-eyebrow">AGENT GATEWAY</span>
          <strong>{{ row.image === 'provider' ? 'Provider → Models' : row.image === 'skills' ? 'Source → Skills' : 'Source → MCPs' }}</strong>
          <span class="gateway-asset-map__arrow" aria-hidden="true">↓</span>
          <span>{{ en ? 'Compatible Agents' : '兼容的 Agents' }}</span>
        </div>
        <div class="gateway-row__text"><h3 class="gateway-row__title">{{ row.title }}</h3><p class="gateway-row__desc">{{ row.desc }}</p><a class="gateway-try" :href="withBase(prefix + row.href)">{{ row.cta }} <span aria-hidden="true">→</span></a></div>
      </article>
    </section>
    <section class="gateway-automation" data-reveal>
      <div><span class="gateway-eyebrow">DESKTOP + CLI</span><h2>{{ en ? 'Give your Agent the same controls.' : '也让你的 Agent 操作这份资源库。' }}</h2><p>{{ en ? 'Inspect agent status and search the registry from the same workspace as the desktop app.' : '从命令行查询 Agent 状态和目录，与桌面端共用一个工作区。' }}</p><a class="gateway-try" :href="withBase(prefix + 'cli')">{{ en ? 'CLI reference' : 'CLI 使用指南' }} →</a></div>
      <pre><code>agent-gateway --json agents
agent-gateway status codex
agent-gateway registry mcps</code></pre>
    </section>
    <section class="gateway-cta" data-reveal><h2 class="gateway-cta__title">{{ en ? 'Start with the Agents you already use.' : '从你正在使用的 Agent 开始。' }}</h2><p class="gateway-cta__desc">{{ en ? 'Install Agent Gateway, create a central asset, then choose its consumers.' : '安装 Agent Gateway，创建一份中央资产，再选择需要使用它的客户端。' }}</p><div class="gateway-cta__actions"><a class="gateway-btn gateway-btn--brand" :href="withBase(prefix + 'install')">{{ en ? 'Install Agent Gateway' : '安装 Agent Gateway' }}</a><a class="gateway-btn gateway-btn--alt" :href="withBase(prefix + 'providers')">{{ en ? 'Provider templates' : 'Provider 模板' }}</a></div></section>
  </div>
</template>

<style scoped>
.gateway-asset-map { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 18px; padding: 40px 24px; border: 1px solid var(--vp-c-divider); border-radius: 18px; background: var(--vp-c-bg-soft); text-align: center; }
.gateway-asset-map__library { display: flex; flex-wrap: wrap; justify-content: center; gap: 14px; }
.gateway-asset-map__library > span { padding: 18px 28px; border: 1px solid var(--vp-c-divider); border-radius: 12px; background: var(--vp-c-bg); font-size: 18px; font-weight: 600; }
.gateway-asset-map__arrow { color: var(--vp-c-text-3); font-size: 28px; }
.gateway-asset-map > strong { font-size: 22px; font-weight: 600; }
.gateway-asset-map > small { color: var(--vp-c-text-2); }
.gateway-asset-map--compact { min-height: 260px; }
</style>
