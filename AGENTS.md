# AGENTS.md — Agent Gateway

本仓是包含 macOS 桌面应用、CLI 和 apps/runtime 后台服务的独立仓库。共享行为由 `apps/macos/Sources/GatewayCore` 维护，GatewayMac 与 GatewayCLI 处理界面和命令行。后台服务由独立的 Agent Gateway Runtime 提供。不得把桌面权限扩大到后台或其他用户进程。

## 数据与验证

- 使用公开 Registry 快照、`packages/data` 和原生资源。保留第三方协议字段与来源标识。数据写入仅限目标用户授权范围，先核对路径、所有者、内容变化和回退方式。禁止将凭据写入日志或 Git。
- 仅投放已声明、验证过的能力。外部资产默认只读，写入前核对操作计划、目标、风险和授权。不得引入旧版工作区回退或迁移用户数据。
- 单元测试隔离用户目录、凭据和网络，按变更运行 `npm run test:native` 与 `npm run test:release`。按项目要求用 `npm run dev:desktop` 在实际用户环境检查开发预览。正式版验收只使用 `/Applications/Agent Gateway.app`。不得自行替换安装。
- 本地开发保留其他会话、服务和工作区。产品操作参考 [架构](docs/architecture.md)、[发布流程](../../agent-wiki/wiki/knowledge/agent-gateway-release.md) 和 [交付约定](../../agent-wiki/wiki/knowledge/repository-delivery.md)。

## Git

在本独立仓执行 status、commit、tag 和 push；父仓不得跟踪其内部文件。提交使用 `<type>(<scope>): <summary>` 并在 body 解释原因。不要提交 `target/`、`dist/`、临时 App、截图或本机配置。

交付授权以父仓 [Standing Authorization](../../AGENTS.md#standing-authorization) 为唯一权威。适用授权下仅提交本次相关改动，推送 `main`，执行 Direct Stable 并验收。用户明确限制时遵守限制，显式选择 Remote PR 时走对应路线。本机安装或替换需要单独授权。

按父仓授权由 `delivery-workflow` 衔接以下阶段。

- 本地 commit & push：`git-delivery` 本地模式
- Remote PR：`git-delivery` PR 模式
- 功能 SHA 落到 `main` 之后的 Stable 观察、复验、重试、安装：`release-workflow`

- 主会话直接完成发布预检、本地构建、上传、验收和证据记录。仅界面操作委派 Terra。对准确的功能或合并 SHA 只触发一次 Direct，保留本机包和签名运行记录，独立核验四资产，审计源码、自动版本元数据、资产及 tag/origin。
- 接续已经启动的发布时，复用精确 run ID、阶段、verifier session、日志和产物记录，从首个未完成阶段继续；不得重复触发、观察或下载。若工具会话不可访问，依据共享证据定位同一执行，并从原持有会话回收最终结果，不重启 verifier。

本地链路要求当前在 `main`，且 local `main` 已包含最新 `origin/main`。不满足则停在该链路内处理，不得因为工作树脏或分叉就改走 Remote PR。Remote PR 链路只在用户明确要求远端 commit / PR / 不移动本地 HEAD 时使用；脏或分叉只约束「不要改用户 checkout」。

- 使用 Direct Stable 时，从 `main` 显式派发 `direct-stable-release.yml` 并选择 `release_type=patch|minor|major`。普通 commit / push 不触发发布；workflow 只处理仍为当前 main head 的普通提交，由所选范围生成 release metadata、Draft 和不可变 Stable tag，拒绝从自动 release commit 再次升版。
- 自动 Quality 暂停。Direct Stable 创建 tag 和 Draft 后，由主会话在 Apple silicon Mac 运行 `bash scripts/release-local.sh vX.Y.Z`，从不可变标签本地打包，直接上传 GitHub 草稿，再由该脚本派发一次 Linux 签名发布。只重试失败阶段，复用同一标签和本机缓存，禁止并行生产同一版本。发布仍必须完成版本、签名、App/DMG、Updater、CLI、完整资产集合和 latest 语义版本顺序检查。
- 用户明确暂不发布时，本地链路停止 push，除非用户另有明确推送要求。其他交付限制同样遵守。交付授权不覆盖无关改动或 Stable tag 人工操作；本机安装需单独授权。
- 功能提交不直接修改 `version.txt`、`CHANGELOG.md` 或 lockfile 版本；这些字段由自动 release commit 统一更新。npm lockfile 只能由 `release-version.mjs` 在无项目 `node_modules` 的临时目录更新；portable dependency closure 失败时不能绕过或手工补 JSON。
- 版本按一次已授权发布所包含的改动范围选择，而不是按每个 commit 自动递增 patch：兼容的修复与细节优化用 patch，兼容的新能力或成组功能用 minor，破坏兼容的接口/配置契约变更用 major。先说明版本选择的理由，再通过 Direct Stable 的显式 `release_type` 执行发布。
- 不手工创建、移动或覆盖 Stable tag，不直接发布 Draft，不以 `--clobber` 修复正式资产。发布缺陷使用新的 main commit 生成下一 patch。
- 发布凭据与 Tauri 签名材料只存在于 GitHub Secrets，不进入日志、fixture、文档或仓库。
