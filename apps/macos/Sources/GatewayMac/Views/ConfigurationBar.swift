import GatewayCore
import SwiftUI

struct ConfigurationBar: View {
    let store: LibraryStore
    let agent: Agent
    let category: AssetCategory
    @State private var locations: [ConfigurationLocation] = []
    @State private var showingAll = false
    @State private var status: String? = "Loading paths…"

    var body: some View {
        let selected = locations.filter { $0.category == category }
        HStack(spacing: 10) {
            Image(systemName: "folder").foregroundStyle(.secondary)
            if let row = selected.first {
                LocationLine(row: row)
            } else {
                Text(status ?? "No declared native path for \(category.title)")
                    .foregroundStyle(.secondary)
                Spacer()
            }
            Divider().frame(height: 15)
            Button("All Paths…", systemImage: "list.bullet") { showingAll = true }
                .labelStyle(.titleAndIcon).fixedSize()
        }
        .font(.callout).buttonStyle(.borderless)
        .padding(.horizontal, 14).padding(.vertical, 9)
        .liquidSurface(14)
        .task(id: store.busy) {
            guard !store.busy else { return }
            let reader = store.reader, id = agent.id
            do {
                let rows = try await Task.detached { try reader.configurationLocations(agentID: id) }.value
                guard !Task.isCancelled else { return }
                locations = rows
                status = nil
            } catch {
                guard !Task.isCancelled else { return }
                locations = []
                status = error.localizedDescription
            }
        }
        .sheet(isPresented: $showingAll) {
            VStack(alignment: .leading, spacing: 14) {
                Text("\(agent.name) · Configuration Paths").font(.title2.bold())
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        if let status { Text(status) }
                        ForEach(agent.categories) { kind in
                            group(kind.title, rows: locations.filter { $0.category == kind })
                        }
                        let plugins = locations.filter(\.isPlugin)
                        if !plugins.isEmpty { group("Plugins", rows: plugins) }
                        group("Instructions", rows: locations.filter { $0.category == nil && !$0.isPlugin })
                    }.padding(.trailing, 10)
                }
                HStack {
                    Spacer()
                    Button("Done") { showingAll = false }.keyboardShortcut(.cancelAction)
                }
            }.padding(22).frame(width: 650, height: 490).liquidSheet()
        }
    }

    private func group(_ title: String, rows: [ConfigurationLocation]) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            Text(title).font(.headline)
            if rows.isEmpty { Text("No native path declared").foregroundStyle(.secondary) }
            ForEach(rows) { row in
                HStack(spacing: 8) {
                    Text(row.role).font(.caption).foregroundStyle(.secondary)
                        .frame(width: 106, alignment: .leading)
                    LocationLine(row: row, wrap: true)
                }
            }
            Divider()
        }.buttonStyle(.borderless)
    }
}

private struct LocationLine: View {
    let row: ConfigurationLocation
    var wrap = false

    var body: some View {
        Text(verbatim: row.displayPath)
            .font(.system(.callout, design: .monospaced))
            .lineLimit(wrap ? nil : 1).truncationMode(.middle)
            .textSelection(.enabled).help(row.copyPath)
            .frame(maxWidth: .infinity, alignment: .leading)
        if row.url == nil {
            if !wrap { Text("Project relative").font(.caption).foregroundStyle(.secondary) }
        } else if !row.exists {
            Text("Not found").font(.caption).foregroundStyle(.secondary)
        }
        Button("Copy Path", systemImage: "doc.on.doc") {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(row.copyPath, forType: .string)
        }.labelStyle(.iconOnly).help("Copy Path")
        if let file = row.url, row.exists {
            Button("Show in Finder", systemImage: "magnifyingglass") {
                NSWorkspace.shared.activateFileViewerSelecting([file])
            }.labelStyle(.iconOnly).help("Show in Finder")
        }
    }
}
