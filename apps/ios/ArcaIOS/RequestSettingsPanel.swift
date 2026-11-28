import SwiftUI

struct RequestSettingsPanel: View {
    private enum Field: Hashable {
        case model, instructions, effort, temperature, topP, maxTokens, advancedJSON
    }

    private enum EffortChoice: String, CaseIterable {
        case automatic = ""
        case none, low, medium, high
        case custom = "Custom"

        var title: String {
            switch self {
            case .automatic: "Default"
            case .custom: "Custom…"
            default: rawValue.capitalized
            }
        }
    }

    let workspace: Workspace
    @Binding var connectionID: UUID?
    @Binding var kind: ModelProtocol
    @Binding var model: String
    @Binding var options: RequestOptions
    let canPreview: Bool
    let mode: RunMode
    let close: () -> Void
    let showProviders: () -> Void
    let configureProvider: (ProviderConnection) -> Void
    let showPresets: () -> Void
    let savePreset: () -> Void
    let showPreview: () -> Void
    let browseModels: (() -> Void)?

    @State private var advanced = false
    @State private var editsCustomEffort = false
    @FocusState private var focusedField: Field?

    private var connection: ProviderConnection? {
        workspace.data.connections.first { $0.id == connectionID }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                if let connection, connection.authentication == .required, connection.credentialID == nil {
                    missingKey(for: connection)
                }
                connectionSection
                instructionsSection
                executionSection
                advancedSection
            }
            .padding(ArcaTheme.gutter)
        }
        .scrollDismissesKeyboard(.interactively)
        .folioBar(.top) { header }
        .folioBar(.bottom) { actionBar }
        .foregroundStyle(ArcaTheme.primary)
        .onChange(of: kind) { _, _ in editsCustomEffort = false }
    }

    private var header: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 0) {
                title.fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 0)
                presetsButton.fixedSize(horizontal: true, vertical: false)
                closeButton
            }
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 0) {
                    title
                    Spacer(minLength: 0)
                    closeButton
                }
                presetsButton
            }
        }
        .padding(.leading, ArcaTheme.gutter)
        .padding(.trailing, 4)
        .padding(.vertical, 4)
    }

    private var title: some View {
        Text("Request Settings")
            .folioType(.title)
            .accessibilityAddTraits(.isHeader)
    }

    private var closeButton: some View {
        ArcaIconButton(symbol: "xmark", label: "Close settings", size: 15, glass: true) {
            focusedField = nil
            close()
        }
        .accessibilityIdentifier("settings.close")
    }

    private var presetsButton: some View {
        Button("Presets") {
            focusedField = nil
            editsCustomEffort = false
            showPresets()
        }
        .buttonStyle(ArcaActionStyle(.quiet))
        .accessibilityIdentifier("settings.presets")
    }

    private func missingKey(for connection: ProviderConnection) -> some View {
        let label = Label("Missing API Key", systemImage: "key")
            .folioType(.control)
            .foregroundStyle(ArcaTheme.warning)
            .accessibilityIdentifier("settings.missingKey")
        let configure = Button("Configure") {
            focusedField = nil
            configureProvider(connection)
        }
        .buttonStyle(ArcaActionStyle(.quiet))
        .accessibilityIdentifier("settings.configureProvider")

        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) {
                label.fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 0)
                configure.fixedSize(horizontal: true, vertical: false)
            }
            VStack(alignment: .leading, spacing: 0) {
                label
                configure
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.leading, 12)
        .padding(.trailing, 4)
        .padding(.vertical, 4)
        .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
        .overlay {
            RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                .strokeBorder(ArcaTheme.warning.opacity(0.35), lineWidth: 0.5)
                .allowsHitTesting(false)
        }
    }

    private var connectionSection: some View {
        ArcaLedgerSection("Connection") {
            if let connection {
                providerMenu(connection)
                    .folioLedgerRow()
                ArcaHairline()
            }
            Button {
                focusedField = nil
                showProviders()
            } label: {
                HStack(spacing: 8) {
                    Text(connection == nil ? "Add Provider" : "Manage Providers")
                        .folioType(.control)
                    Spacer(minLength: 0)
                    Image(systemName: "chevron.right")
                        .folioType(.caption)
                        .accessibilityHidden(true)
                }
                .folioLedgerRow()
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .foregroundStyle(ArcaTheme.accentText)
            .accessibilityLabel(connection == nil ? "Add provider" : "Manage providers")
            .accessibilityIdentifier("settings.providers")
            if let connection {
                ArcaHairline()
                pickerRow("Protocol") {
                    Picker("Request protocol", selection: $kind) {
                        ForEach(connection.availableProtocols) { item in
                            Text(workspace.catalog?.label(item) ?? item.rawValue).tag(item)
                        }
                    }
                    .accessibilityIdentifier("request.protocol")
                }
                ArcaHairline()
                modelRow
                    .folioLedgerRow()
            }
        }
    }

    private func providerMenu(_ selected: ProviderConnection) -> some View {
        Menu {
            Picker("Select provider", selection: $connectionID) {
                ForEach(workspace.orderedConnections) { item in
                    Label {
                        Text(item.name)
                    } icon: {
                        ProviderIcon.menuImage(item.providerKind)
                    }
                    .tag(Optional(item.id))
                }
            }
            .pickerStyle(.inline)
        } label: {
            HStack(spacing: 10) {
                ProviderIcon(id: selected.providerKind, size: 28)
                Text(selected.name)
                    .folioType(.control)
                    .foregroundStyle(ArcaTheme.primary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                Image(systemName: "chevron.up.chevron.down")
                    .folioType(.caption)
                    .foregroundStyle(ArcaTheme.accentText)
                    .accessibilityHidden(true)
            }
            .frame(minHeight: ArcaTheme.control, alignment: .leading)
            .contentShape(Rectangle())
        }
        .menuOrder(.fixed)
        .accessibilityLabel("Select provider")
        .accessibilityValue(selected.name)
        .accessibilityIdentifier("settings.providerChoice")
    }

    private var modelRow: some View {
        VStack(alignment: .leading, spacing: 7) {
            field("Model ID", placeholder: "Enter model ID", text: $model,
                  focus: .model, id: "request.model")
            if let browseModels {
                Button {
                    focusedField = nil
                    browseModels()
                } label: {
                    Label("Browse Models", systemImage: "list.bullet")
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(ArcaActionStyle(.secondary))
                .accessibilityIdentifier("request.browseModels")
            }
        }
    }

    private var instructionsSection: some View {
        ArcaLedgerSection("Instructions") {
            VStack(alignment: .leading, spacing: 7) {
                Text("System instructions").folioType(.control)
                TextField("Optional", text: $options.instructions,
                          prompt: Text("Optional").foregroundStyle(ArcaTheme.tertiary), axis: .vertical)
                    .folioType(.body)
                    .lineLimit(2...5)
                    .padding(10)
                    .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                    .focused($focusedField, equals: .instructions)
                    .accessibilityLabel("System instructions")
                    .accessibilityIdentifier("options.instructions")
            }
            .folioLedgerRow()
        }
    }

    private var executionSection: some View {
        ArcaLedgerSection("Execution") {
            if mode == .agent {
                if let capability = AgentCapability.forProtocol(kind) {
                    Label(capability.title, systemImage: capability == .webSearch ? "globe" : "wrench.and.screwdriver")
                        .folioType(.control)
                        .foregroundStyle(ArcaTheme.secondary)
                        .folioLedgerRow()
                } else {
                    Text("Choose Chat Completions or Responses for Agent.")
                        .folioType(.caption)
                        .foregroundStyle(ArcaTheme.secondary)
                        .folioLedgerRow()
                }
            } else {
                Toggle(isOn: $options.streaming) {
                    Text("Streaming").folioType(.control)
                }
                .tint(ArcaTheme.accent)
                .folioLedgerRow()
                .accessibilityLabel("Stream response")
                .accessibilityIdentifier("options.streaming")
            }
            if kind.supportsEffort {
                ArcaHairline()
                pickerRow("Reasoning effort") {
                    Picker("Reasoning effort", selection: effortChoice) {
                        ForEach(EffortChoice.allCases, id: \.self) { item in
                            Text(item.title).tag(item)
                        }
                    }
                    .accessibilityIdentifier("options.effort")
                }
                if effortChoice.wrappedValue == .custom {
                    ArcaHairline()
                    field("Custom effort", placeholder: "Default", text: $options.effort,
                          focus: .effort, id: "options.customEffort")
                        .folioLedgerRow()
                }
            }
            if kind == .openAIResponses {
                ArcaHairline()
                Toggle(isOn: Binding(get: { options.requestReasoningSummary == true },
                                     set: { options.requestReasoningSummary = $0 ? true : nil })) {
                    Text("Request Reasoning Summary").folioType(.control)
                }
                .tint(ArcaTheme.accent)
                .folioLedgerRow()
                .accessibilityIdentifier("options.reasoningSummary")
            }
        }
    }

    private var effortChoice: Binding<EffortChoice> {
        Binding(get: {
            if editsCustomEffort { return .custom }
            let value = options.effort.trimmingCharacters(in: .whitespacesAndNewlines)
            return EffortChoice(rawValue: value) ?? .custom
        }, set: { item in
            focusedField = nil
            editsCustomEffort = item == .custom
            if item != .custom { options.effort = item.rawValue }
        })
    }

    private var advancedSection: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button {
                focusedField = nil
                advanced.toggle()
            } label: {
                HStack(spacing: 8) {
                    Text("Advanced Sampling & JSON").folioType(.control)
                    Spacer(minLength: 0)
                    Image(systemName: advanced ? "chevron.up" : "chevron.down")
                        .folioType(.caption)
                        .foregroundStyle(ArcaTheme.secondary)
                        .accessibilityHidden(true)
                }
                .folioLedgerRow()
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityValue(advanced ? "Expanded" : "Collapsed")
            .accessibilityIdentifier("options.advanced")
            if advanced {
                if kind.supportsSampling {
                    ArcaHairline()
                    field("Temperature", placeholder: "Default", text: $options.temperature,
                          focus: .temperature, id: "options.temperature", keyboard: .decimalPad)
                        .folioLedgerRow()
                    ArcaHairline()
                    field("Top P", placeholder: "Default", text: $options.topP,
                          focus: .topP, id: "options.topP", keyboard: .decimalPad)
                        .folioLedgerRow()
                }
                ArcaHairline()
                field("Max output tokens", placeholder: "Default", text: $options.maxTokens,
                      focus: .maxTokens, id: "options.maxTokens", keyboard: .numberPad)
                    .folioLedgerRow()
                ArcaHairline()
                advancedJSONRow
                    .folioLedgerRow()
            }
        }
        .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
        .overlay {
            RoundedRectangle(cornerRadius: ArcaTheme.cardRadius)
                .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                .allowsHitTesting(false)
        }
    }

    private var advancedJSONRow: some View {
        let hasIssue = hasInvalidAdvancedJSON
        return VStack(alignment: .leading, spacing: 7) {
            Text("Advanced JSON").folioType(.control)
            TextField("{ }", text: $options.advancedJSON,
                      prompt: Text("{ }").foregroundStyle(ArcaTheme.tertiary), axis: .vertical)
                .lineLimit(3...8)
                .folioType(.code)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(10)
                .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                .overlay {
                    if hasIssue {
                        RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                            .strokeBorder(ArcaTheme.error)
                            .allowsHitTesting(false)
                    }
                }
                .focused($focusedField, equals: .advancedJSON)
                .accessibilityLabel("Advanced JSON")
                .accessibilityIdentifier("options.json")
            if hasIssue {
                Text("Advanced JSON must be a JSON object under 64 KiB.")
                    .folioType(.caption)
                    .foregroundStyle(ArcaTheme.error)
            }
        }
    }

    private var hasInvalidAdvancedJSON: Bool {
        let text = options.advancedJSON
        if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return false }
        guard text.utf8.count <= 65_536 else { return true }
        return (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? JSONObject == nil
    }

    private var actionBar: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                previewButton(fixedWidth: true)
                saveButton(fixedWidth: true)
            }
            VStack(spacing: 8) {
                previewButton(fixedWidth: false)
                saveButton(fixedWidth: false)
            }
        }
        .padding(.horizontal, ArcaTheme.gutter)
        .padding(.vertical, 8)
    }

    private func previewButton(fixedWidth: Bool) -> some View {
        Button {
            focusedField = nil
            showPreview()
        } label: {
            Text("Preview Request")
                .fixedSize(horizontal: fixedWidth, vertical: true)
                .frame(maxWidth: .infinity)
        }
        .folioAction(.secondary)
        .disabled(!canPreview)
        .accessibilityIdentifier("request.preview")
    }

    private func saveButton(fixedWidth: Bool) -> some View {
        Button {
            focusedField = nil
            savePreset()
        } label: {
            Text("Save Preset")
                .fixedSize(horizontal: fixedWidth, vertical: true)
                .frame(maxWidth: .infinity)
        }
        .folioAction(.primary)
        .disabled(connection == nil || model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        .accessibilityIdentifier("settings.savePreset")
    }

    private func pickerRow<Content: View>(_ title: String, @ViewBuilder picker: () -> Content) -> some View {
        let control = picker()
            .labelsHidden()
            .pickerStyle(.menu)
            .tint(ArcaTheme.accentText)
            .frame(minHeight: ArcaTheme.control, alignment: .leading)
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) {
                Text(title).folioType(.control).fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 0)
                control.fixedSize(horizontal: true, vertical: false)
            }
            VStack(alignment: .leading, spacing: 0) {
                Text(title).folioType(.control)
                control
            }
        }
        .folioLedgerRow()
    }

    private func field(_ title: String, placeholder: String, text: Binding<String>, focus: Field, id: String,
                       keyboard: UIKeyboardType = .default) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(title).folioType(.control)
            TextField(placeholder, text: text, prompt: Text(placeholder).foregroundStyle(ArcaTheme.tertiary))
                .keyboardType(keyboard)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .folioType(.code)
                .padding(.horizontal, 10)
                .frame(minHeight: ArcaTheme.control)
                .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                .focused($focusedField, equals: focus)
                .submitLabel(.done)
                .onSubmit { focusedField = nil }
                .accessibilityLabel(title)
                .accessibilityIdentifier(id)
        }
    }
}
