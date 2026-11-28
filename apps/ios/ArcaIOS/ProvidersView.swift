import SwiftUI
import UniformTypeIdentifiers

struct ProviderListView: View {
    let workspace: Workspace
    private let opensEditorDirectly: Bool

    @Environment(\.dismiss) private var dismiss
    @State private var editor: ProviderConnection?
    @State private var showTemplates = false
    @State private var showImport = false
    @State private var deleting: ProviderConnection?
    @State private var notice: String?

    init(workspace: Workspace, initialEditor: ProviderConnection? = nil) {
        self.workspace = workspace
        opensEditorDirectly = initialEditor != nil
        _editor = State(initialValue: initialEditor)
    }

    var body: some View {
        NavigationStack {
            if opensEditorDirectly, let editor {
                ConnectionEditor(workspace: workspace, initial: editor, close: { dismiss() })
            } else {
                connections
            }
        }
    }

    private var connections: some View {
        let ordered = workspace.orderedConnections
        return List {
            if let issue = workspace.startupIssue {
                ArcaNotice(issue, tone: .warning)
                    .padding(.vertical, 8)
                    .providerListRow()
            }
            if ordered.isEmpty {
                ArcaEmptyState(title: "No Providers", actionTitle: "Add Provider") {
                    showTemplates = true
                }
                .providerListRow()
                .listRowSeparator(.hidden)
            }
            ForEach(ordered) { connection in
                let pinned = workspace.isConnectionPinned(connection.id)
                Button { editor = connection } label: {
                    ConfiguredProviderRow(connection: connection, pinned: pinned)
                }
                .buttonStyle(.plain)
                .modifier(ProviderRowActions(pinned: pinned, toggle: {
                    do { try workspace.toggleConnectionPin(connection.id) }
                    catch { notice = error.localizedDescription }
                }, delete: { deleting = connection }))
                .providerListRow()
            }
        }
        .providerListStyle()
        .folioSheet("Providers")
        .tint(ArcaTheme.accentText)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button("Done") { dismiss() }
                    .accessibilityIdentifier("providers.done")
            }
            ToolbarItemGroup(placement: .topBarTrailing) {
                Button("Import") { showImport = true }
                Button("Add Provider", systemImage: "plus") { showTemplates = true }
                    .labelStyle(.iconOnly)
                    .accessibilityIdentifier("providers.add")
            }
        }
        .sheet(item: $editor) { connection in
            NavigationStack {
                ConnectionEditor(workspace: workspace, initial: connection) { editor = nil }
            }
        }
        .sheet(isPresented: $showTemplates) {
            NavigationStack {
                TemplatePicker(workspace: workspace) { showTemplates = false }
            }
        }
        .fileImporter(isPresented: $showImport, allowedContentTypes: [.json]) { result in
            do { notice = try workspace.importRegistry(from: result.get()) }
            catch { notice = error.localizedDescription }
        }
        .alert("Providers", isPresented: Binding(get: { notice != nil }, set: { if !$0 { notice = nil } })) {
            Button("OK", role: .cancel) { notice = nil }
        } message: {
            Text(notice ?? "")
        }
        .confirmationDialog(
            "Delete \"\(deleting?.name ?? "")\"?",
            isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
            titleVisibility: .visible,
            presenting: deleting
        ) { connection in
            Button("Delete Provider", role: .destructive) {
                do { try workspace.remove(connection) }
                catch { notice = error.localizedDescription }
            }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text("This removes the connection, its saved API key, and its presets.")
        }
    }
}

private struct ConfiguredProviderRow: View {
    let connection: ProviderConnection
    let pinned: Bool
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        HStack(spacing: 10) {
            ProviderIcon(id: connection.providerKind, size: 24)
            let detailsLayout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 7))
                : AnyLayout(HStackLayout(spacing: 8))
            detailsLayout {
                VStack(alignment: .leading, spacing: 4) {
                    Text(connection.name).fontWeight(.semibold).folioType(.body)
                        .foregroundStyle(ArcaTheme.primary)
                    Text(connection.baseURL).folioType(.code)
                        .foregroundStyle(ArcaTheme.secondary)
                        .lineLimit(1).truncationMode(.middle)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                credentialStatus
            }
            if pinned { pinIndicator }
            Image(systemName: "chevron.right")
                .font(.caption2.weight(.semibold))
                .foregroundStyle(ArcaTheme.tertiary)
                .accessibilityHidden(true)
        }
        .padding(.vertical, 10)
        .frame(minHeight: 58)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var credentialStatus: some View {
        let status: (title: String, color: Color, description: String)
        if connection.authentication == .none {
            status = ("No Auth", ArcaTheme.secondary, "No authentication")
        } else if connection.credentialID != nil {
            status = ("Key Saved", ArcaTheme.success, "Key saved in Keychain")
        } else {
            let description = connection.authentication == .required ? "No API key saved" : "No optional API key saved"
            status = ("No Key", ArcaTheme.warning, description)
        }
        return Text(status.title)
            .folioType(.caption)
            .foregroundStyle(status.color)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(status.color.opacity(0.10), in: Capsule())
            .fixedSize(horizontal: true, vertical: false)
            .accessibilityLabel(status.description)
    }
}

private struct TemplatePicker: View {
    let workspace: Workspace
    let close: () -> Void
    @State private var search = ""
    @State private var notice: String?

    var body: some View {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        let matching = workspace.orderedTemplates.filter {
            query.isEmpty || $0.name.localizedCaseInsensitiveContains(query) || $0.id.localizedCaseInsensitiveContains(query)
        }
        let pinned = matching.filter { workspace.isTemplatePinned($0.id) }
        let unpinned = matching.filter { !workspace.isTemplatePinned($0.id) }

        List {
            NavigationLink {
                ConnectionEditor(workspace: workspace, initial: custom, isNew: true, close: close)
            } label: {
                templateLabel(
                    id: "custom", name: "Custom", detail: "Configure any compatible endpoint", pinned: false
                )
            }
            .providerListRow()
            if !pinned.isEmpty {
                Section {
                    ForEach(pinned) { templateRow($0, pinned: true) }
                } header: {
                    ArcaSettingsLabel(text: "Pinned")
                }
            }
            if !unpinned.isEmpty {
                Section {
                    ForEach(unpinned) { templateRow($0, pinned: false) }
                } header: {
                    ArcaSettingsLabel(text: "Templates")
                }
            } else if matching.isEmpty {
                ArcaEmptyState(title: query.isEmpty ? "No Templates Available" : "No Matching Templates")
                    .providerListRow()
                    .listRowSeparator(.hidden)
            }
        }
        .providerListStyle()
        .folioSheet("Add Provider")
        .tint(ArcaTheme.accentText)
        .searchable(text: $search, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search templates…")
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel", action: close) }
        }
        .alert("Providers", isPresented: Binding(get: { notice != nil }, set: { if !$0 { notice = nil } })) {
            Button("OK", role: .cancel) { notice = nil }
        } message: {
            Text(notice ?? "")
        }
    }

    private var custom: ProviderConnection {
        ProviderConnection(
            name: "", providerKind: "custom", baseURL: "",
            routes: [ModelProtocol.openAIChat.rawValue: "/chat/completions"], authentication: .required
        )
    }

    private func templateRow(_ template: ProviderTemplate, pinned: Bool) -> some View {
        NavigationLink {
            ConnectionEditor(
                workspace: workspace, initial: template.connection,
                placeholder: template.defaultBaseUrl, isNew: true, close: close
            )
        } label: {
            templateLabel(
                id: template.id, name: template.name,
                detail: workspace.catalog?.label(template.defaultProtocol) ?? template.defaultProtocol.rawValue,
                pinned: pinned
            )
        }
        .modifier(ProviderRowActions(pinned: pinned, toggle: {
            do { try workspace.toggleTemplatePin(template.id) }
            catch { notice = error.localizedDescription }
        }))
        .providerListRow()
    }

    private func templateLabel(id: String, name: String, detail: String, pinned: Bool) -> some View {
        HStack(spacing: 10) {
            ProviderIcon(id: id, size: 24)
            VStack(alignment: .leading, spacing: 4) {
                Text(name).fontWeight(.semibold).folioType(.body)
                    .foregroundStyle(ArcaTheme.primary)
                Text(detail).folioType(.caption).foregroundStyle(ArcaTheme.secondary)
            }
            Spacer(minLength: 0)
            if pinned { pinIndicator }
        }
        .padding(.vertical, 8)
        .frame(minHeight: 52)
    }
}

private extension View {
    func providerListStyle() -> some View {
        listStyle(.plain)
            .scrollContentBackground(.hidden)
            .scrollDismissesKeyboard(.interactively)
            .frame(maxWidth: ArcaTheme.readingMax)
    }

    func providerListRow() -> some View {
        listRowInsets(EdgeInsets(top: 0, leading: ArcaTheme.gutter, bottom: 0, trailing: ArcaTheme.gutter))
            .listRowBackground(Color.clear)
            .listRowSeparatorTint(ArcaTheme.hairline)
    }

    func connectionInput() -> some View {
        padding(.horizontal, 10)
            .frame(minHeight: ArcaTheme.control)
            .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
    }
}

private var pinIndicator: some View {
    Image(systemName: "pin.fill")
        .font(.caption)
        .foregroundStyle(ArcaTheme.accentText)
        .accessibilityLabel("Pinned")
}

private struct ProviderRowActions: ViewModifier {
    let pinned: Bool
    let toggle: () -> Void
    var delete: (() -> Void)? = nil

    func body(content: Content) -> some View {
        content
            .swipeActions(edge: .leading, allowsFullSwipe: false) { pinButton.tint(ArcaTheme.accent) }
            .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                if let delete { deleteButton(delete) }
            }
            .contextMenu {
                pinButton
                if let delete { deleteButton(delete) }
            }
            .accessibilityActions {
                pinButton
                if let delete { deleteButton(delete) }
            }
    }

    private var pinButton: some View {
        Button(pinned ? "Unpin" : "Pin", systemImage: pinned ? "pin.slash" : "pin", action: toggle)
    }

    private func deleteButton(_ action: @escaping () -> Void) -> some View {
        Button("Delete", systemImage: "trash", role: .destructive, action: action)
    }
}

private struct ConnectionEditor: View {
    private enum Field: Hashable {
        case top, name, baseURL, key, protocols, path(ModelProtocol)
    }

    let workspace: Workspace
    let close: () -> Void
    let placeholder: String?
    let isNew: Bool

    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var draft: ProviderConnection
    @State private var key = ""
    @State private var clearKey = false
    @State private var disabledPaths: [ModelProtocol: String] = [:]
    @State private var didAttemptSave = false
    @State private var saveError: String?
    @State private var keyError: String?

    init(
        workspace: Workspace, initial: ProviderConnection, placeholder: String? = nil,
        isNew: Bool = false, close: @escaping () -> Void
    ) {
        self.workspace = workspace
        self.placeholder = placeholder
        self.isNew = isNew
        self.close = close
        _draft = State(initialValue: initial)
    }

    var body: some View {
        let issues = didAttemptSave ? validationIssues : [:]
        ScrollViewReader { scroll in
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    if let saveError { ArcaNotice(saveError, tone: .error) }
                    identity(issues)
                    authentication
                    protocols(issues)
                }
                .id(Field.top)
                .padding(ArcaTheme.gutter)
                .frame(maxWidth: ArcaTheme.readingMax)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
            .folioSheet(isNew ? "New Connection" : "Edit Connection")
            .tint(ArcaTheme.accentText)
            .navigationBarBackButtonHidden()
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") {
                        if isNew { dismiss() } else { close() }
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { save(scroll: scroll) }
                        .fontWeight(.semibold)
                        .accessibilityIdentifier("connection.save")
                }
            }
        }
        .onChange(of: draft) { _, _ in
            saveError = nil
            keyError = nil
        }
        .onChange(of: key) { _, _ in
            saveError = nil
            keyError = nil
        }
    }

    private func identity(_ issues: [Field: String]) -> some View {
        ArcaLedgerSection("Identity") {
            VStack(alignment: .leading, spacing: 6) {
                fieldLabel("Name")
                TextField("Name", text: $draft.name, prompt: Text("Provider name").foregroundStyle(ArcaTheme.tertiary))
                    .folioType(.body)
                    .connectionInput()
                    .accessibilityIdentifier("connection.name")
                fieldError(issues[.name])
            }
            .folioLedgerRow()
            .id(Field.name)
            ArcaHairline()
            VStack(alignment: .leading, spacing: 6) {
                fieldLabel("Base URL")
                TextField(
                    "Base URL", text: $draft.baseURL,
                    prompt: Text(placeholder ?? "https://api.example.com/v1").foregroundStyle(ArcaTheme.tertiary)
                )
                .folioType(.code)
                .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                .connectionInput()
                .accessibilityIdentifier("connection.url")
                fieldError(issues[.baseURL])
            }
            .folioLedgerRow()
            .id(Field.baseURL)
        }
    }

    private var authentication: some View {
        ArcaLedgerSection("Authentication") {
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading))
                : AnyLayout(HStackLayout(spacing: 8))
            layout {
                fieldLabel("Auth Method")
                    .frame(maxWidth: .infinity, alignment: .leading)
                Picker("Auth Method", selection: $draft.authentication) {
                    ForEach(Authentication.allCases) { Text($0.label).tag($0) }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .frame(minHeight: ArcaTheme.control)
                .accessibilityLabel("Auth Method")
            }
            .folioLedgerRow()
            if draft.authentication != .none {
                ArcaHairline()
                apiKey
            } else if draft.credentialID != nil {
                ArcaHairline()
                Text("Saving removes the API key for this connection.")
                    .folioType(.caption)
                    .foregroundStyle(ArcaTheme.secondary)
                    .folioLedgerRow()
            }
        }
    }

    private var apiKey: some View {
        let saved = draft.credentialID != nil && !clearKey
        return VStack(alignment: .leading, spacing: 6) {
            fieldLabel("API Key")
            SecureField(
                "API Key", text: $key,
                prompt: Text(saved ? "•••••••••••• (Saved in Keychain)" : "Enter API key").foregroundStyle(ArcaTheme.tertiary)
            )
            .folioType(.body)
            .textInputAutocapitalization(.never).autocorrectionDisabled()
            .connectionInput()
            .accessibilityIdentifier("connection.key")
            fieldError(keyError)
            if draft.credentialID != nil && key.isEmpty {
                Button(role: clearKey ? nil : .destructive) {
                    clearKey.toggle()
                    saveError = nil
                    keyError = nil
                } label: {
                    Label(
                        clearKey ? "Keep Saved Key" : "Remove Saved Key",
                        systemImage: clearKey ? "arrow.uturn.backward" : "trash"
                    )
                    .folioType(.control)
                    .frame(minHeight: ArcaTheme.control)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .foregroundStyle(clearKey ? ArcaTheme.accentText : ArcaTheme.error)
                if clearKey {
                    Text("The saved key will be removed when you save.")
                        .folioType(.caption)
                        .foregroundStyle(ArcaTheme.secondary)
                }
            } else if draft.credentialID == nil {
                Text("API keys are stored in this device’s Keychain.")
                    .folioType(.caption)
                    .foregroundStyle(ArcaTheme.secondary)
            }
        }
        .folioLedgerRow()
        .id(Field.key)
    }

    private func protocols(_ issues: [Field: String]) -> some View {
        ArcaLedgerSection("Protocols & Paths") {
            if let issue = issues[.protocols] {
                fieldError(issue).folioLedgerRow()
                ArcaHairline()
            }
            ForEach(ModelProtocol.allCases) { kind in
                if kind != ModelProtocol.allCases.first { ArcaHairline() }
                protocolRow(kind, issue: issues[.path(kind)])
            }
        }
        .id(Field.protocols)
    }

    private func protocolRow(_ kind: ModelProtocol, issue: String?) -> some View {
        let id = kind.rawValue
        let definition = workspace.catalog?.definition(kind)
        let label = definition?.label ?? id

        return VStack(alignment: .leading, spacing: 6) {
            Toggle(isOn: Binding(
                get: { draft.routes[id] != nil },
                set: { enabled in
                    if enabled {
                        draft.routes[id] = disabledPaths.removeValue(forKey: kind) ?? definition?.endpointPath ?? ""
                    } else {
                        disabledPaths[kind] = draft.routes.removeValue(forKey: id)
                    }
                }
            )) {
                Text(label).folioType(.control)
            }
            .frame(minHeight: ArcaTheme.control)
            .tint(ArcaTheme.accent)
            if draft.routes[id] != nil {
                TextField("Request path", text: Binding(
                    get: { draft.routes[id] ?? "" },
                    set: { draft.routes[id] = $0 }
                ))
                .folioType(.code)
                .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                .connectionInput()
                .accessibilityLabel("\(label) path")
                fieldError(issue)
            }
        }
        .folioLedgerRow()
        .id(Field.path(kind))
    }

    private func fieldLabel(_ label: String) -> some View {
        Text(label).folioType(.control).accessibilityHidden(true)
    }

    @ViewBuilder
    private func fieldError(_ message: String?) -> some View {
        if let message {
            Text(message).folioType(.caption).foregroundStyle(ArcaTheme.error)
        }
    }

    private var validationIssues: [Field: String] {
        var issues: [Field: String] = [:]
        let name = draft.name.trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty || name.count > 120 {
            issues[.name] = "Enter a connection name of 1 to 120 characters."
        }
        do {
            let components = try draft.baseComponents()
            if draft.authentication != .none && components.scheme != "https" {
                issues[.baseURL] = "Use HTTPS for connections that send an API key."
            }
        } catch {
            issues[.baseURL] = error.localizedDescription
        }
        let enabled = draft.availableProtocols
        if enabled.isEmpty { issues[.protocols] = "Enable at least one protocol." }
        for kind in enabled {
            do { _ = try draft.endpoint(kind) }
            catch { issues[.path(kind)] = error.localizedDescription }
        }
        return issues
    }

    private func save(scroll: ScrollViewProxy) {
        didAttemptSave = true
        saveError = nil
        keyError = nil
        let issues = validationIssues
        let fields: [Field] = [.name, .baseURL, .protocols] + draft.availableProtocols.map(Field.path)
        if let field = fields.first(where: { issues[$0] != nil }) {
            scroll.scrollTo(field, anchor: .top)
            return
        }
        do {
            _ = try workspace.save(draft, key: key, clearKey: clearKey)
            close()
        } catch {
            if let failure = error as? ArcaError, case .keychain = failure {
                keyError = failure.localizedDescription
                scroll.scrollTo(Field.key, anchor: .top)
            } else {
                saveError = error.localizedDescription
                scroll.scrollTo(Field.top, anchor: .top)
            }
        }
    }
}
