import SwiftUI

struct PlaygroundView: View {
    private enum Sheet: Identifiable {
        case providers(ProviderConnection?), preview(String, RequestPreviewSource), presets, presetName, models(ProviderConnection, ModelListPlan?, [CatalogModel])
        case history(RequestHistoryRecord)

        var id: String {
            switch self {
            case .providers(let connection): connection?.id.uuidString ?? "providers"
            case .preview: "preview"
            case .presets: "presets"
            case .presetName: "presetName"
            case .models: "models"
            case .history(let record): record.summary.id.uuidString
            }
        }
    }

    private struct SentPreview {
        let requestID: UUID
        let connection: ProviderConnection
        let kind: ModelProtocol
        let model: String
        let options: RequestOptions
        let text: String
    }

    let workspace: Workspace
    let history: RequestHistory
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var textSize
    @Environment(\.horizontalSizeClass) private var widthClass
    @State private var mode = RunMode.request
    @State private var activeChat: ChatSession?
    @State private var resumedTurns: Int?
    @State private var recent: [RunMode: RequestHistoryRecord] = [:]
    @State private var followOutput = true
    @State private var connectionID: UUID?
    @State private var kind: ModelProtocol = .openAIChat
    @State private var model = ""
    @State private var prompt = ""
    @State private var options = RequestOptions()
    @State private var sidePanel: SidePanel?
    @State private var sheet: Sheet?
    @State private var presetFeedback: UUID?
    @State private var message: String?
    @State private var running: Task<Void, Never>?
    @State private var submittedRequest: RequestHistoryRecord?
    @State private var output = ProviderText()
    @State private var sentPreview: SentPreview?
    @State private var activities: [AgentActivity] = []
    @FocusState private var composing: Bool

    private static let client = ProviderClient()

    private var connection: ProviderConnection? {
        workspace.data.connections.first { $0.id == connectionID }
    }

    private var hasPrompt: Bool {
        !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var hasModel: Bool {
        !model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var capability: AgentCapability? { mode == .agent ? AgentCapability.forProtocol(kind) : nil }

    private var needsKey: Bool {
        connection.map { $0.authentication == .required && $0.credentialID == nil } ?? false
    }

    var body: some View {
        GeometryReader { geometry in
            editorAndPanels(width: geometry.size.width)
        }
        .foregroundStyle(ArcaTheme.primary)
        .background(ArcaTheme.canvas.ignoresSafeArea())
        .overlay(alignment: .top) {
            if presetFeedback != nil {
                Label("Preset Applied", systemImage: "checkmark.circle.fill")
                    .folioType(.control)
                    .foregroundStyle(ArcaTheme.success)
                    .padding(.horizontal, 14).padding(.vertical, 10)
                    .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                    .overlay {
                        RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                            .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                    }
                    .padding(.top, 6)
                    .allowsHitTesting(false)
            }
        }
        .task(id: presetFeedback) {
            guard presetFeedback != nil else { return }
            try? await Task.sleep(for: .seconds(2))
            if !Task.isCancelled { presetFeedback = nil }
        }
        .environment(\.openURL, OpenURLAction { url in
            ["https", "http"].contains(url.scheme?.lowercased() ?? "") ? .systemAction : .discarded
        })
        .sheet(item: $sheet) { visible in
            switch visible {
            case .providers(let editor):
                ProviderListView(workspace: workspace, initialEditor: editor)
            case .preview(let text, let source):
                RequestPreviewView(text: text, source: source)
            case .presets:
                PresetListView(workspace: workspace) { preset in
                    apply(preset)
                    sheet = nil
                }
            case .presetName:
                PresetNameView(existingNames: workspace.data.presets.map(\.name), save: savePreset(named:))
            case .models(let provider, let list, let bundled):
                ModelListView(provider: provider.name, providerKind: provider.providerKind, selectedID: model, load: {
                    guard let list else { return bundled }
                    do {
                        let key = list.usesAPIKey ? try workspace.readKey(
                            for: provider, requiringCredential: list.spec.credential == .required
                        ) : nil
                        return try await Self.client.listModels(list, key: key)
                    } catch {
                        guard !Task.isCancelled, !bundled.isEmpty else { throw error }
                        return bundled
                    }
                }, select: { id in
                    if connection == provider { model = id }
                })
            case .history(let record):
                RequestHistoryDetail(record: record, catalog: workspace.catalog)
            }
        }
        .alert("Model Request", isPresented: Binding(get: { message != nil }, set: { if !$0 { message = nil } })) {
            Button("OK") { message = nil }
        } message: {
            Text(message ?? "")
        }
        .onAppear { syncConnections() }
        .onChange(of: workspace.data.connections) { _, _ in syncConnections() }
        .onChange(of: connectionID) { _, _ in syncProtocol() }
        .onChange(of: kind) { _, new in
            if !new.supportsEffort { options.effort = "" }
            if !new.supportsSampling {
                options.temperature = ""
                options.topP = ""
            }
        }
    }

    @ViewBuilder
    private func editorAndPanels(width: CGFloat) -> some View {
        if widthClass == .regular && width >= 820 {
            HStack(spacing: 0) {
                if sidePanel == .history {
                    dockedPanel(.history, width: ArcaTheme.historyWidth)
                    verticalRule
                }
                workbench
                if sidePanel == .settings {
                    verticalRule
                    dockedPanel(.settings, width: ArcaTheme.settingsWidth)
                }
            }
            .folioBar(.top) { workbenchChrome }
        } else {
            CompactSidebars(width: width, openPanel: sidePanel, selectPanel: setPanel,
                            dismissKeyboard: { composing = false }) {
                workbench.folioBar(.top) { workbenchChrome }
            } panel: { side in
                panel(side)
            }
        }
    }

    private var workbenchChrome: some View {
        VStack(spacing: 0) {
            header
            modeSwitch
        }
    }

    private func dockedPanel(_ side: SidePanel, width: CGFloat) -> some View {
        panel(side)
            .frame(width: width)
            .background {
                ArcaTheme.sidebarCanvas
            }
    }

    private var verticalRule: some View {
        Rectangle().fill(ArcaTheme.hairline).frame(width: 0.5).accessibilityHidden(true)
    }

    @ViewBuilder
    private func panel(_ side: SidePanel) -> some View {
        switch side {
        case .history:
            RequestHistoryPanel(history: history, close: { setPanel(nil) }, newChat: newChat,
                                allowNewChat: running == nil, open: openHistory,
                                activeConversationID: activeChat?.id, inspect: inspectHistory)
        case .settings:
            RequestSettingsPanel(
                workspace: workspace, connectionID: $connectionID, kind: $kind,
                model: $model, options: $options, canPreview: hasModel && connection != nil,
                mode: mode, close: { setPanel(nil) }, showProviders: { sheet = .providers(nil) },
                configureProvider: { sheet = .providers($0) },
                showPresets: { sheet = .presets },
                savePreset: { sheet = .presetName },
                showPreview: showPreview,
                browseModels: !canBrowseModels ? nil : showModelList
            )
        }
    }

    private var header: some View {
        ArcaGlassGroup {
            HStack(spacing: 8) {
                ArcaIconButton(symbol: "clock.arrow.circlepath", label: "History", size: 19,
                               active: sidePanel == .history, glass: true) {
                    setPanel(sidePanel == .history ? nil : .history)
                }
                .accessibilityIdentifier("request.history")
                Button {
                    composing = false
                    if canBrowseModels { showModelList() } else { setPanel(.settings) }
                } label: {
                    ArcaTelemetryPill(
                        model: hasModel ? model : (connection == nil ? "Arca" : "Select Model"),
                        protocolName: connection == nil ? nil : shortProtocol,
                        providerKind: connection?.providerKind, status: targetSignal,
                        providerName: connection?.name, selectable: true
                    )
                }
                .buttonStyle(.plain)
                .accessibilityHint(needsKey ? "API key missing. Open model or request settings." : "Choose a model or configure the request")
                .accessibilityIdentifier("request.target")
                ArcaIconButton(symbol: "slider.horizontal.3", label: "Request Settings", size: 19,
                               active: sidePanel == .settings, glass: true) {
                    setPanel(sidePanel == .settings ? nil : .settings)
                }
                .accessibilityIdentifier("request.settings")
            }
        }
        .frame(maxWidth: ArcaTheme.readingMax)
        .padding(.horizontal, ArcaTheme.gutter).padding(.vertical, 8)
        .frame(maxWidth: .infinity)
    }

    private var targetSignal: ArcaSignal {
        if running != nil { return .active }
        if needsKey || (connection != nil && !hasModel) { return .warning }
        let outcome = mode == .chat ? activeChat?.turns.last?.summary.outcome : recent[mode]?.summary.outcome
        if outcome == .failed { return .error }
        if outcome == .stopped { return .warning }
        return .idle
    }

    private var shortProtocol: String {
        switch kind {
        case .openAIChat: "Chat Completions"
        case .openAIResponses: "Responses"
        case .anthropic: "Messages"
        case .geminiGenerate: "generateContent"
        case .geminiInteractions: "Interactions"
        case .bedrock: "Converse"
        }
    }

    private var modeSwitch: some View {
        Group {
            if #available(iOS 26.0, *), !textSize.isAccessibilitySize {
                nativeModePicker
                    .frame(minHeight: ArcaTheme.control)
                    .padding(.trailing, mode == .chat ? ArcaTheme.control + 8 : 0)
                    .overlay(alignment: .trailing) {
                        if mode == .chat {
                            newChatButton.labelStyle(.iconOnly)
                        }
                    }
            } else {
                adaptiveModeButtons
            }
        }
        .frame(maxWidth: ArcaTheme.readingMax, alignment: .leading)
        .padding(.horizontal, ArcaTheme.gutter).padding(.bottom, 6)
        .frame(maxWidth: .infinity, alignment: .center)
    }

    @available(iOS 26.0, *)
    @ViewBuilder
    private var nativeModePicker: some View {
        let picker = Picker("Run Mode", selection: Binding(get: { mode }, set: setMode)) {
            ForEach(RunMode.allCases) { value in
                Text(value.title)
                    .tag(value)
                    .accessibilityIdentifier("mode.\(value.rawValue)")
            }
        }
        .labelsHidden()
        .controlSize(.large)
        .disabled(running != nil)
        .accessibilityIdentifier("run.mode")

        if #available(iOS 27.0, *) {
            picker.pickerStyle(.tabs)
        } else {
            picker.pickerStyle(.segmented)
        }
    }

    private var adaptiveModeButtons: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 6) {
                modeButtons
                Spacer(minLength: 0)
                if mode == .chat { newChatButton }
            }
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 4) { modeButtons }
                if mode == .chat { newChatButton }
            }
            VStack(alignment: .leading, spacing: 0) {
                Menu {
                    ForEach(RunMode.allCases) { value in
                        Button { setMode(value) } label: {
                            if value == mode { Label(value.title, systemImage: "checkmark") }
                            else { Text(value.title) }
                        }
                    }
                } label: {
                    Label(mode.title, systemImage: "chevron.up.chevron.down")
                        .folioType(.control)
                        .frame(minHeight: ArcaTheme.control)
                }
                .accessibilityLabel("Run Mode")
                .accessibilityValue(mode.title)
                .disabled(running != nil)
                if mode == .chat { newChatButton }
            }
        }
    }

    private var modeButtons: some View {
        ForEach(RunMode.allCases) { value in
            Button { setMode(value) } label: {
                Text(value.title).folioType(.control).fixedSize(horizontal: true, vertical: false)
                    .foregroundStyle(value == mode ? ArcaTheme.accentText : ArcaTheme.secondary)
                    .padding(.horizontal, 10)
                    .frame(minHeight: ArcaTheme.control)
                    .background(value == mode ? ArcaTheme.interactive : .clear,
                                in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityAddTraits(value == mode ? .isSelected : [])
            .accessibilityIdentifier("mode.\(value.rawValue)")
            .disabled(running != nil)
        }
    }

    private var newChatButton: some View {
        Button("New Chat", systemImage: "square.and.pencil", action: newChat)
            .buttonStyle(ArcaActionStyle(.quiet))
            .disabled(running != nil)
            .accessibilityIdentifier("chat.new")
    }

    private var setupAction: String? {
        if connection == nil { return "Add Provider" }
        if needsKey { return "Configure API Key" }
        if !hasModel {
            return !canBrowseModels ? "Enter Model ID" : "Browse Models"
        }
        if mode == .agent && capability == nil { return "Request Settings" }
        return nil
    }

    private func configureTarget() {
        if connection == nil {
            sheet = .providers(nil)
        } else if needsKey {
            sheet = .providers(connection)
        } else if !hasModel, canBrowseModels {
            showModelList()
        } else {
            setPanel(.settings)
        }
    }

    private var workbench: some View {
        ScrollViewReader { scroll in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 24) {
                    stage
                    Color.clear.frame(height: 1).id("workbench.end").accessibilityHidden(true)
                }
                .padding(.horizontal, ArcaTheme.gutter).padding(.vertical, 20)
                .frame(maxWidth: ArcaTheme.readingMax).frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
            .simultaneousGesture(DragGesture().onChanged { value in
                if running != nil && value.translation.height > 12 { followOutput = false }
            })
            .onChange(of: submittedRequest?.summary.id) { _, id in
                if id != nil { followOutput = true }
                if followOutput { scroll.scrollTo("workbench.end", anchor: .bottom) }
            }
            .onChange(of: output) { _, _ in
                if followOutput && running != nil { scroll.scrollTo("workbench.end", anchor: .bottom) }
            }
            .onChange(of: activities.count) { _, _ in
                if followOutput && running != nil { scroll.scrollTo("workbench.end", anchor: .bottom) }
            }
            .onChange(of: activeChat?.id) { _, _ in
                if mode == .chat { scroll.scrollTo("workbench.end", anchor: .bottom) }
            }
            .overlay(alignment: .bottomTrailing) {
                if !followOutput && running != nil {
                    Button("Jump to Bottom", systemImage: "arrow.down") {
                        followOutput = true
                        scroll.scrollTo("workbench.end", anchor: .bottom)
                    }
                    .folioAction(.secondary)
                    .padding(.trailing, ArcaTheme.gutter).padding(.bottom, 8)
                }
            }
            .folioBar(.bottom) { composer }
        }
    }

    @ViewBuilder
    private var stage: some View {
        if let resumedTurns, mode == .chat {
            Label(resumedTurns == 1 ? "Resumed · 1 turn" : "Resumed · \(resumedTurns) turns", systemImage: "arrow.uturn.forward")
                .folioType(.telemetry).foregroundStyle(ArcaTheme.secondary)
        }
        if mode == .agent, let capability, recent[.agent] != nil {
            let label = capability == .webSearch ? "Web Search" : "Calculator · Device Time"
            Label(label, systemImage: capability == .webSearch ? "globe" : "wrench.and.screwdriver")
                .folioType(.telemetry).foregroundStyle(ArcaTheme.secondary)
        }
        if mode == .chat, let chat = activeChat, !chat.turns.isEmpty {
            ForEach(chat.turns, id: \.summary.id) { record in
                turn(record, isLatest: record.summary.id == chat.turns.last?.summary.id)
            }
        } else if mode != .chat, let record = recent[mode] {
            turn(record, isLatest: true)
        } else {
            ArcaEmptyState(title: emptyTitle, detail: emptyDetail, actionTitle: setupAction, action: configureTarget)
                .padding(.vertical, 32)
        }
    }

    private var emptyTitle: String {
        if connection == nil { return "No Provider Configured" }
        if !hasModel { return "Select a Model" }
        switch mode {
        case .request: return "Single-shot request"
        case .chat: return "Start a conversation"
        case .agent: return capability?.title ?? "Run an agent"
        }
    }

    private var emptyDetail: String? {
        if connection == nil { return "Add a provider to start sending requests." }
        if !hasModel { return "Choose a model or enter its ID in Request Settings." }
        if mode == .agent {
            switch capability {
            case .webSearch: return "Search the web and open cited sources."
            case .deviceTools: return "Use the calculator or check the device time."
            case nil: return "Choose Chat Completions for device tools or Responses for web search."
            }
        }
        return nil
    }

    private func turn(_ record: RequestHistoryRecord, isLatest: Bool) -> some View {
        let isRunning = submittedRequest?.summary.id == record.summary.id
        var visible = record
        if isRunning {
            visible.response = output.text
            visible.reasoning = output.reasoning.isEmpty ? nil : output.reasoning
            visible.activities = activities
        }
        let canRetry = isLatest && running == nil && [.failed, .stopped].contains(record.summary.outcome) && prompt == record.prompt
        return WorkbenchTurn(record: visible, running: isRunning, isLatest: isLatest, retry: canRetry ? send : nil)
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 4) {
            composerControls
            if needsKey {
                Button("Missing API Key", systemImage: "key", action: configureTarget)
                    .folioAction(.secondary)
                    .accessibilityHint("Open the provider connection editor")
            }
        }
        .frame(maxWidth: ArcaTheme.readingMax)
        .padding(.horizontal, ArcaTheme.gutter).padding(.vertical, 8)
        .frame(maxWidth: .infinity)
    }

    @ViewBuilder
    private var composerControls: some View {
        if #available(iOS 26.0, *) {
            let shape = RoundedRectangle(cornerRadius: ArcaTheme.glassInputRadius)
            ArcaGlassGroup {
                HStack(alignment: .bottom, spacing: 8) {
                    promptField
                        .padding(.horizontal, 16).padding(.vertical, 12)
                        .frame(minHeight: 50)
                        .glassEffect(.regular, in: shape)
                        .overlay {
                            if composing {
                                shape.strokeBorder(ArcaTheme.accent, lineWidth: 1)
                                    .allowsHitTesting(false)
                            }
                        }
                    sendButton
                }
            }
        } else {
            let shape = RoundedRectangle(cornerRadius: ArcaTheme.composerRadius)
            HStack(alignment: .bottom, spacing: 8) {
                promptField
                    .padding(.leading, 12).padding(.vertical, 10)
                    .frame(minHeight: ArcaTheme.control)
                sendButton
            }
            .padding(4)
            .background(ArcaTheme.surface, in: shape)
            .overlay {
                shape.strokeBorder(composing ? ArcaTheme.accent : ArcaTheme.hairline,
                                   lineWidth: composing ? 1 : 0.5)
                    .allowsHitTesting(false)
            }
        }
    }

    private var promptField: some View {
        TextField("Message Arca", text: $prompt,
                  prompt: Text("Message Arca…").foregroundStyle(ArcaTheme.tertiary), axis: .vertical)
            .folioType(.body)
            .lineLimit(1...6)
            .focused($composing)
            .accessibilityIdentifier("request.prompt")
    }

    @ViewBuilder
    private var sendButton: some View {
        let sending = running != nil
        let icon = Image(systemName: sending ? "stop.fill" : "arrow.up")
            .font(.system(size: 16, weight: .semibold))
        Group {
            if #available(iOS 26.0, *) {
                Button(action: sending ? stop : send) {
                    icon.frame(width: 26, height: 26)
                }
                .buttonStyle(.glassProminent)
                .buttonBorderShape(.circle)
                .controlSize(.large)
                .tint(sending ? ArcaTheme.warning : ArcaTheme.accent)
            } else {
                let background = sending ? ArcaTheme.warning : hasPrompt ? ArcaTheme.accent : ArcaTheme.interactive
                let foreground = sending ? ArcaTheme.canvas : hasPrompt ? ArcaTheme.onAccent : ArcaTheme.secondary
                Button(action: sending ? stop : send) {
                    icon.foregroundStyle(foreground)
                        .frame(width: 38, height: 38)
                        .background(background, in: RoundedRectangle(cornerRadius: sending ? 8 : 19))
                        .frame(width: ArcaTheme.control, height: ArcaTheme.control)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .accessibilityLabel(sending ? "Stop request" : "Send request")
        .accessibilityIdentifier(sending ? "request.stop" : "request.send")
        .disabled(!sending && !hasPrompt)
    }

    private func setPanel(_ panel: SidePanel?) {
        composing = false
        withAnimation(reduceMotion ? .easeInOut(duration: 0.15) : .spring(response: 0.30, dampingFraction: 0.88)) {
            sidePanel = panel
        }
    }

    private func setMode(_ value: RunMode) {
        guard running == nil else { return }
        mode = value
        setPanel(nil)
    }

    private func newChat() {
        guard running == nil else { return }
        activeChat = nil
        resumedTurns = nil
        setMode(.chat)
    }

    private func syncConnections() {
        if connection == nil { connectionID = workspace.data.connections.first?.id }
        syncProtocol()
    }

    private func syncProtocol() {
        guard let connection, !connection.availableProtocols.contains(kind) else { return }
        let template = template(for: connection)
        kind = template.map(\.defaultProtocol).flatMap { connection.availableProtocols.contains($0) ? $0 : nil }
            ?? connection.availableProtocols.first ?? .openAIChat
    }

    private func template(for connection: ProviderConnection) -> ProviderTemplate? {
        workspace.catalog?.providers.first { $0.id == connection.providerKind }
    }

    private func modelCatalogSpec(for connection: ProviderConnection) -> ModelCatalogSpec? {
        if connection.providerKind != "custom", let template = template(for: connection) {
            return template.liveModelCatalog
        }
        return ModelCatalogSpec.forProtocol(kind)
    }

    private var canBrowseModels: Bool {
        guard let connection else { return false }
        return modelCatalogSpec(for: connection) != nil ||
            !(workspace.catalog?.bundledModels(for: connection.providerKind) ?? []).isEmpty
    }

    private func showModelList() {
        guard let connection else { return }
        let bundled = workspace.catalog?.bundledModels(for: connection.providerKind) ?? []
        let template = template(for: connection)
        let spec = template?.discovery == "static" ? nil : modelCatalogSpec(for: connection)
        do {
            let list = try spec.map {
                try ModelListPlan(connection: connection, spec: $0, preferred: template?.defaultProtocol ?? kind,
                                  catalog: workspace.catalog)
            }
            if list != nil || !bundled.isEmpty { sheet = .models(connection, list, bundled) }
        } catch {
            if bundled.isEmpty { message = error.localizedDescription }
            else { sheet = .models(connection, nil, bundled) }
        }
    }

    private func openHistory(_ row: RequestHistory.Row) {
        do {
            if let id = row.latest.conversationID {
                guard running == nil else { throw ArcaError.message("Stop the current request before opening a chat.") }
                let chat = try history.loadChat(id)
                if let saved = workspace.data.connections.first(where: { $0.id == chat.connectionID }) {
                    connectionID = saved.id
                    if let previous = row.latest.protocolKind, saved.availableProtocols.contains(previous) {
                        kind = previous
                    }
                    syncProtocol()
                    model = row.latest.model
                }
                activeChat = chat
                resumedTurns = chat.turns.count
                setMode(.chat)
            } else {
                inspectHistory(row)
            }
        } catch {
            message = error.localizedDescription
        }
    }

    private func inspectHistory(_ row: RequestHistory.Row) {
        do {
            let record = try history.load(row.latest.id)
            setPanel(nil)
            sheet = .history(record)
        } catch {
            message = error.localizedDescription
        }
    }

    private func plan(prompt input: String) throws -> RequestPlan {
        guard let connection else { throw ArcaError.message("Select a provider first.") }
        if mode == .chat {
            if kind == .geminiInteractions {
                throw ArcaError.message("Choose Gemini generateContent for multi-turn Chat.")
            }
            if let activeChat {
                let origin = try connection.origin()
                guard activeChat.connectionID == connection.id,
                      activeChat.origin.map({ $0 == origin }) ?? true else {
                    throw ArcaError.message("Select the original provider and address or start a new chat.")
                }
            }
        }
        if mode == .agent && capability == nil {
            throw ArcaError.message("Choose Chat Completions for device tools or Responses for web search.")
        }
        return try RequestPlan(connection: connection, kind: kind, model: model, prompt: input, options: options,
            context: mode == .chat ? activeChat?.context ?? [] : [], agent: capability)
    }

    private func showPreview() {
        let last = mode == .chat ? activeChat?.turns.last : recent[mode]
        if !hasPrompt, let sentPreview, sentPreview.requestID == last?.summary.id,
           sentPreview.connection == connection, sentPreview.kind == kind, sentPreview.options == options,
           sentPreview.model == model.trimmingCharacters(in: .whitespacesAndNewlines) {
            sheet = .preview(sentPreview.text, .lastRequest)
            return
        }
        do {
            let input = hasPrompt ? prompt : "Write a one-sentence greeting."
            sheet = .preview(try plan(prompt: input).preview, hasPrompt ? .draft : .sample)
        } catch {
            message = error.localizedDescription
        }
    }

    private func savePreset(named name: String) throws {
        guard let connection else { throw ArcaError.message("Select a provider first.") }
        _ = try RequestPlan(connection: connection, kind: kind, model: model, prompt: "Preview", options: options)
        let preset = RequestPreset(name: name, connectionID: connection.id, kind: kind,
            model: model.trimmingCharacters(in: .whitespacesAndNewlines), options: options)
        try workspace.savePreset(preset)
    }

    private func apply(_ preset: RequestPreset) {
        guard let saved = workspace.data.connections.first(where: { $0.id == preset.connectionID }),
              saved.availableProtocols.contains(preset.kind) else {
            message = "This preset's connection or protocol has changed."
            return
        }
        connectionID = saved.id
        kind = preset.kind
        model = preset.model
        options = preset.options
        presetFeedback = UUID()
    }

    private func send() {
        guard running == nil else { return }
        guard let connection, hasModel else {
            configureTarget()
            return
        }
        composing = false
        do {
            let request = try plan(prompt: prompt)
            let key = try workspace.readKey(for: connection)
            let agent = capability
            let origin = try connection.origin()
            if mode == .chat && activeChat == nil {
                activeChat = ChatSession(id: UUID(), connectionID: connection.id, origin: origin)
            }
            let record = RequestHistoryRecord(connection: connection, origin: origin,
                model: model.trimmingCharacters(in: .whitespacesAndNewlines), prompt: prompt,
                kind: kind, mode: mode, conversationID: mode == .chat ? activeChat?.id : nil)
            sentPreview = SentPreview(requestID: record.summary.id, connection: connection, kind: kind,
                                     model: record.summary.model, options: options, text: request.preview)
            submittedRequest = record
            resumedTurns = nil
            prompt = ""
            output = ProviderText()
            activities = []
            store(record)
            running = Task { @MainActor in
                defer {
                    if submittedRequest?.summary.id == record.summary.id {
                        running = nil
                        submittedRequest = nil
                    }
                }
                do {
                    let reply: AgentReply
                    if let agent {
                        reply = try await Self.client.runAgent(request, capability: agent, key: key) { activity in
                            if submittedRequest?.summary.id == record.summary.id { updateActivity(activity) }
                        }
                    } else {
                        let answer = try await Self.client.send(request, key: key) { fragment in
                            if submittedRequest?.summary.id == record.summary.id { output.append(fragment) }
                        }
                        reply = AgentReply(answer: answer, sources: [])
                    }
                    if submittedRequest?.summary.id == record.summary.id {
                        output = reply.answer.content
                        store(record.finished(.completed, content: output, answer: reply.answer,
                                              activities: activities, sources: reply.sources))
                    }
                } catch {
                    if !Task.isCancelled && submittedRequest?.summary.id == record.summary.id {
                        restorePrompt(record)
                        store(record.finished(.failed, content: output, error: error.localizedDescription,
                                              activities: activities))
                    }
                }
            }
        } catch {
            message = error.localizedDescription
        }
    }

    private func updateActivity(_ activity: AgentActivity) {
        if let index = activities.firstIndex(where: { $0.id == activity.id }) {
            activities[index] = activity
        } else {
            activities.append(activity)
        }
    }

    private func store(_ record: RequestHistoryRecord) {
        history.save(record)
        if record.summary.runMode == .chat {
            activeChat?.update(record)
        } else {
            recent[record.summary.runMode] = record
        }
    }

    private func stop() {
        guard let record = submittedRequest else { return }
        running?.cancel()
        restorePrompt(record)
        let completed = activities.map { activity in
            activity.state == .running
                ? AgentActivity(id: activity.id, title: activity.title, detail: "Stopped", state: .failed)
                : activity
        }
        store(record.finished(.stopped, content: output, error: "Request stopped", activities: completed))
        running = nil
        submittedRequest = nil
    }

    private func restorePrompt(_ record: RequestHistoryRecord) {
        if prompt.isEmpty { prompt = record.prompt }
    }
}
