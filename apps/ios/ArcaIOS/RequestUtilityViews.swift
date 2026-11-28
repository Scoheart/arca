import SwiftUI
import UIKit

struct PresetListView: View {
    let workspace: Workspace
    let select: (RequestPreset) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Group {
                if workspace.data.presets.isEmpty {
                    ArcaEmptyState(title: "No Saved Presets",
                                   detail: "Save your current request setup from Request Settings.")
                } else {
                    presetList
                }
            }
            .folioSheet("Request Presets")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }
                }
            }
            .alert("Request Presets", isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
                Button("OK") { error = nil }
            } message: {
                Text(error ?? "")
            }
        }
    }

    private var presetList: some View {
        List(workspace.data.presets) { preset in
            Button {
                select(preset)
            } label: {
                presetRow(preset)
            }
            .buttonStyle(.plain)
            .listRowInsets(EdgeInsets())
            .listRowBackground(ArcaTheme.surface)
            .listRowSeparatorTint(ArcaTheme.hairline)
            .swipeActions {
                Button("Delete", systemImage: "trash", role: .destructive) {
                    do { try workspace.deletePreset(preset.id) }
                    catch { self.error = error.localizedDescription }
                }
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .contentMargins(.horizontal, ArcaTheme.gutter, for: .scrollContent)
    }

    private func presetRow(_ preset: RequestPreset) -> some View {
        let provider = workspace.data.connections.first { $0.id == preset.connectionID }

        return HStack(alignment: .top, spacing: 10) {
            if let provider {
                ProviderIcon(id: provider.providerKind, size: 28)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(preset.name).folioType(.title)
                Text(provider?.name ?? "Provider unavailable")
                    .folioType(.caption)
                    .foregroundStyle(provider == nil ? ArcaTheme.warning : ArcaTheme.secondary)
                Text(preset.model).folioType(.telemetry).foregroundStyle(ArcaTheme.secondary)
                Text(summary(for: preset.options)).folioType(.caption).foregroundStyle(ArcaTheme.secondary)
            }
            .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            Image(systemName: "chevron.right")
                .folioType(.caption)
                .foregroundStyle(ArcaTheme.tertiary)
                .accessibilityHidden(true)
        }
        .folioLedgerRow()
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private func summary(for options: RequestOptions) -> String {
        let response = options.streaming ? "Stream" : "Single response"
        let effort = options.effort.trimmingCharacters(in: .whitespacesAndNewlines)
        return effort.isEmpty ? response : "\(response) · \(effort.capitalized)"
    }
}

struct PresetNameView: View {
    let existingNames: [String]
    let save: (String) throws -> Void
    @Environment(\.dismiss) private var dismiss
    @FocusState private var editingName: Bool
    @State private var name = ""
    @State private var error: String?

    private var trimmedName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var nameExists: Bool { existingNames.contains(trimmedName) }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    nameField
                    if let error {
                        ArcaNotice(error, tone: .error)
                    } else if nameExists {
                        ArcaNotice("A preset with this name already exists.", tone: .warning)
                    }
                }
                .padding(ArcaTheme.gutter)
            }
            .scrollDismissesKeyboard(.interactively)
            .folioBar(.bottom) {
                saveBar
            }
            .folioSheet("Save Preset")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
            }
        }
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
    }

    private var nameField: some View {
        TextField("Preset name", text: $name, prompt: Text("Preset name").foregroundStyle(ArcaTheme.tertiary))
            .folioType(.body)
            .folioLedgerRow()
            .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
            .overlay {
                RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                    .strokeBorder(editingName ? ArcaTheme.accent : ArcaTheme.hairline, lineWidth: editingName ? 1 : 0.5)
                    .allowsHitTesting(false)
            }
            .accessibilityLabel("Preset name")
            .accessibilityIdentifier("preset.name")
            .focused($editingName)
            .submitLabel(.done)
            .onSubmit {
                if nameExists { editingName = false }
                else { saveName() }
            }
            .onChange(of: name) { _, _ in error = nil }
            .task { editingName = true }
    }

    private var saveBar: some View {
        Button(action: saveName) {
            Text(nameExists ? "Replace Preset" : "Save Preset")
                .frame(maxWidth: .infinity)
        }
        .folioAction(.primary)
        .disabled(trimmedName.isEmpty)
        .accessibilityIdentifier("preset.save")
        .padding(ArcaTheme.gutter)
    }

    private func saveName() {
        guard !trimmedName.isEmpty else {
            error = "Enter a name for the preset."
            return
        }
        do {
            try save(trimmedName)
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

enum RequestPreviewSource {
    case draft, sample, lastRequest
}

struct RequestPreviewView: View {
    @Environment(\.dismiss) private var dismiss
    @AppStorage("arca.requestPreview.wrapLines") private var wrapsLines = false
    @State private var copyID: UUID?
    private let preview: RequestPreviewContent?
    private let source: RequestPreviewSource

    init(text: String, source: RequestPreviewSource) {
        preview = RequestPreviewContent(text)
        self.source = source
    }

    var body: some View {
        NavigationStack {
            Group {
                if let preview {
                    previewPage(preview)
                } else {
                    ArcaEmptyState(title: "Request Preview Unavailable")
                }
            }
            .folioSheet(source == .lastRequest ? "Last Request" : "Request Preview")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                        .accessibilityIdentifier("preview.done")
                }
            }
        }
        .presentationDetents([.large])
        .task(id: copyID) {
            guard copyID != nil else { return }
            do { try await Task.sleep(for: .milliseconds(1500)) }
            catch { return }
            copyID = nil
        }
    }

    private func previewPage(_ content: RequestPreviewContent) -> some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if source == .sample {
                        Text("Preview uses a sample prompt.")
                            .folioType(.caption)
                            .foregroundStyle(ArcaTheme.secondary)
                            .accessibilityIdentifier("preview.samplePrompt")
                    }
                    requestLine(content)
                    ArcaLedgerSection("Headers") {
                        ForEach(content.headers) { header in
                            if header.id != content.headers.first?.id { ArcaHairline() }
                            headerRow(header)
                        }
                    }
                    bodySection(content.json, height: max(200, geometry.size.height * 0.52))
                }
                .frame(maxWidth: ArcaTheme.readingMax)
                .padding(ArcaTheme.gutter)
                .frame(maxWidth: .infinity)
            }
        }
    }

    private func requestLine(_ content: RequestPreviewContent) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Text(content.method)
                .folioType(.telemetry)
                .foregroundStyle(ArcaTheme.onAccent)
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .background(ArcaTheme.accent, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                .fixedSize(horizontal: true, vertical: false)
                .accessibilityLabel("HTTP method \(content.method)")
            Text(content.url)
                .folioType(.code)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 5)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityIdentifier("request.previewURL")
        }
        .folioLedgerRow()
        .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
        .overlay {
            RoundedRectangle(cornerRadius: ArcaTheme.cardRadius)
                .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                .allowsHitTesting(false)
        }
    }

    private func headerRow(_ header: RequestPreviewContent.Header) -> some View {
        let name = Text(header.name).folioType(.telemetry).foregroundStyle(ArcaTheme.secondary)
        let value = Text(header.value).folioType(.code)
            .foregroundStyle(header.isCredential ? ArcaTheme.warning : ArcaTheme.primary)

        return ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                name.fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 0)
                value.fixedSize(horizontal: true, vertical: false)
            }
            VStack(alignment: .leading, spacing: 4) {
                name
                value
            }
        }
        .folioLedgerRow()
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("request.previewHeader.\(header.name)")
    }

    private func bodySection(_ json: String, height: CGFloat) -> some View {
        let title = ArcaSettingsLabel(text: "Body (JSON)")
        let wrap = Toggle("Wrap", isOn: $wrapsLines)
            .folioType(.control)
            .tint(ArcaTheme.accent)
            .frame(minHeight: ArcaTheme.control)
            .fixedSize(horizontal: true, vertical: false)
            .accessibilityLabel("Wrap lines")
            .accessibilityIdentifier("preview.wrapLines")
        let copy = Button {
            UIPasteboard.general.string = json
            copyID = UUID()
            UIAccessibility.post(notification: .announcement, argument: "Copied JSON")
        } label: {
            Label(copyID == nil ? "Copy JSON" : "Copied",
                  systemImage: copyID == nil ? "doc.on.doc" : "checkmark")
        }
        .buttonStyle(ArcaActionStyle(.quiet))
        .accessibilityIdentifier("preview.copyJSON")

        return VStack(alignment: .leading, spacing: 4) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) {
                    title.fixedSize()
                    Spacer(minLength: 8)
                    wrap
                    copy.fixedSize()
                }
                VStack(alignment: .leading, spacing: 4) {
                    title
                    wrap
                    copy
                }
            }
            jsonBody(json)
                .frame(height: height)
                .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
                .clipShape(RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
        }
    }

    @ViewBuilder
    private func jsonBody(_ json: String) -> some View {
        if wrapsLines {
            SelectableJSONView(json: json)
        } else {
            GeometryReader { viewport in
                ScrollView(.horizontal) {
                    SelectableJSONView(json: json, minimumUnwrappedWidth: viewport.size.width)
                        .frame(height: viewport.size.height)
                }
                .scrollBounceBehavior(.basedOnSize)
            }
        }
    }
}

private struct SelectableJSONView: UIViewRepresentable {
    let json: String
    var minimumUnwrappedWidth: CGFloat?

    func makeUIView(context: Context) -> UITextView {
        let view = UITextView(usingTextLayoutManager: true)
        view.backgroundColor = .clear
        view.textColor = UIColor(ArcaTheme.primary)
        view.font = UIFontMetrics(forTextStyle: .subheadline)
            .scaledFont(for: .monospacedSystemFont(ofSize: ArcaTextRole.code.size, weight: .regular))
        view.adjustsFontForContentSizeCategory = true
        view.isEditable = false
        view.isSelectable = true
        view.textContainerInset = UIEdgeInsets(top: 12, left: 12, bottom: 12, right: 12)
        view.textContainer.lineFragmentPadding = 0
        view.accessibilityIdentifier = "request.previewBody"
        view.accessibilityLabel = "Request body"
        return view
    }

    func updateUIView(_ view: UITextView, context: Context) {
        if view.text != json {
            view.text = json
            view.accessibilityValue = json
        }
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView view: UITextView, context: Context) -> CGSize? {
        guard let minimumUnwrappedWidth, let height = proposal.height, let font = view.font else { return nil }
        let inset = view.textContainerInset
        let unbounded = CGFloat.greatestFiniteMagnitude
        let measured = (json as NSString).boundingRect(
            with: CGSize(width: unbounded, height: unbounded),
            options: .usesLineFragmentOrigin,
            attributes: [.font: font], context: nil
        )
        let width = ceil(measured.width) + inset.left + inset.right
        return CGSize(width: max(minimumUnwrappedWidth, width), height: height)
    }
}

private struct RequestPreviewContent {
    struct Header: Identifiable {
        let name: String
        let value: String
        let isCredential: Bool
        var id: String { name }

        init(name: String, value: String) {
            self.name = name
            switch name.lowercased() {
            case "authorization":
                self.value = "Bearer •••••••• (Redacted)"
                isCredential = true
            case "x-api-key", "x-goog-api-key":
                self.value = "•••••••• (Redacted)"
                isCredential = true
            default:
                self.value = value
                isCredential = false
            }
        }
    }

    let method: String
    let url: String
    let headers: [Header]
    let json: String

    init?(_ text: String) {
        guard let separator = text.range(of: "\n\n") else { return nil }
        let lines = text[..<separator.lowerBound].split(separator: "\n")
        guard let request = lines.first?.split(separator: " ", maxSplits: 1), request.count == 2 else { return nil }

        method = String(request[0])
        url = String(request[1])
        headers = lines.dropFirst().compactMap { line in
            guard let colon = line.firstIndex(of: ":") else { return nil }
            let name = line[..<colon].trimmingCharacters(in: .whitespaces)
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            return Header(name: name, value: value)
        }
        json = String(text[separator.upperBound...])
    }
}
