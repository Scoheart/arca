import SwiftUI

struct ModelListView: View {
    let provider: String
    var providerKind: String? = nil
    let selectedID: String
    let load: () async throws -> [CatalogModel]
    let select: (String) -> Void

    private enum LoadState {
        case loading, loaded([CatalogModel]), failed(String)
    }

    @Environment(\.dismiss) private var dismiss
    @State private var state = LoadState.loading
    @State private var query = ""
    @State private var refresh = 0

    var body: some View {
        NavigationStack {
            catalog
                .folioSheet("Models")
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { dismiss() }
                            .accessibilityIdentifier("models.done")
                    }
                    ToolbarItem(placement: .primaryAction) {
                        Button("Refresh Models", systemImage: "arrow.clockwise", action: refreshModels)
                            .labelStyle(.iconOnly)
                            .disabled(isLoading)
                            .accessibilityIdentifier("models.refresh")
                    }
                }
                .task(id: refresh) {
                    state = .loading
                    do {
                        let models = try await load()
                        if !Task.isCancelled { state = .loaded(models) }
                    } catch {
                        if !Task.isCancelled { state = .failed(error.localizedDescription) }
                    }
                }
        }
    }

    @ViewBuilder
    private var catalog: some View {
        if #available(iOS 26.0, *) {
            content
                .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always),
                            prompt: "Search by name or model ID")
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
        } else {
            VStack(spacing: 0) {
                ArcaSearchField("Search by name or model ID", text: $query, identifier: "models.search")
                    .frame(maxWidth: ArcaTheme.readingMax)
                    .padding(.horizontal, ArcaTheme.gutter)
                    .padding(.vertical, 10)
                ArcaHairline()
                content.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        switch state {
        case .loading:
            ProgressView {
                Text("Fetching models…")
                    .folioType(.control)
                    .foregroundStyle(ArcaTheme.secondary)
            }
            .tint(ArcaTheme.accent)
        case .loaded(let models):
            modelRows(models)
        case .failed(let message):
            failure(message)
        }
    }

    private var isLoading: Bool {
        if case .loading = state { return true }
        return false
    }

    private func refreshModels() {
        state = .loading
        refresh += 1
    }

    @ViewBuilder
    private func modelRows(_ models: [CatalogModel]) -> some View {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let visible = needle.isEmpty ? models : models.filter {
            $0.id.localizedCaseInsensitiveContains(needle) || ($0.name?.localizedCaseInsensitiveContains(needle) ?? false)
        }
        if visible.isEmpty {
            if needle.isEmpty {
                ArcaEmptyState(title: "No Models Found", actionTitle: "Refresh", action: refreshModels)
            } else {
                ArcaEmptyState(title: "No Models Found", actionTitle: "Clear Search") { query = "" }
            }
        } else {
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 8) {
                        if let providerKind { ProviderIcon(id: providerKind, size: 22) }
                        ArcaSettingsLabel(text: provider)
                    }
                    LazyVStack(spacing: 0) {
                        ForEach(visible) { model in
                            modelRow(model)
                            if model.id != visible.last?.id { ArcaHairline() }
                        }
                    }
                    .background(ArcaTheme.surface)
                    .clipShape(RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
                    .overlay {
                        RoundedRectangle(cornerRadius: ArcaTheme.cardRadius)
                            .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                            .allowsHitTesting(false)
                    }
                }
                .frame(maxWidth: ArcaTheme.readingMax)
                .padding(ArcaTheme.gutter)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
        }
    }

    private func modelRow(_ model: CatalogModel) -> some View {
        let isSelected = model.id == selectedID
        return Button {
            select(model.id)
            dismiss()
        } label: {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(model.id)
                        .folioType(.telemetry)
                        .foregroundStyle(ArcaTheme.primary)
                    if let name = model.name, name != model.id {
                        Text(name)
                            .folioType(.caption)
                            .foregroundStyle(ArcaTheme.secondary)
                    }
                }
                .multilineTextAlignment(.leading)
                Spacer(minLength: 0)
                if isSelected {
                    Image(systemName: "checkmark")
                        .folioType(.control)
                        .foregroundStyle(ArcaTheme.accentText)
                        .accessibilityHidden(true)
                }
            }
            .folioLedgerRow()
            .background(isSelected ? ArcaTheme.interactive : Color.clear)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(isSelected ? .isSelected : [])
        .accessibilityIdentifier("model.\(model.id)")
    }

    private func failure(_ message: String) -> some View {
        ViewThatFits(in: .vertical) {
            failureMessage(message)
            ScrollView { failureMessage(message) }
        }
    }

    private func failureMessage(_ message: String) -> some View {
        VStack(spacing: 12) {
            Text("Could Not Load Models")
                .folioType(.title)
                .accessibilityAddTraits(.isHeader)
            Text(message)
                .folioType(.body)
                .foregroundStyle(ArcaTheme.error)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("models.error")
            Button("Retry", action: refreshModels)
                .folioAction(.primary)
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: 440)
        .padding(ArcaTheme.gutter)
        .frame(maxWidth: .infinity)
    }
}
