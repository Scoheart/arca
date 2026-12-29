import GatewayCore
import SwiftUI

struct RemoteModelBindingTarget: Identifiable {
    let id: String
    let model: String
    let protocolName: String
    let currentProfileID: String?

    var destination: String {
        protocolName == "openai-responses"
            ? "https://ai-gateway.scoheart.com/models/v1/responses"
            : protocolName == "openai-completions"
                ? "https://ai-gateway.scoheart.com/models/v1/chat/completions"
                : "Unknown Gateway destination"
    }
}

struct RemoteModelBindingSheet: View {
    @Environment(\.dismiss) private var dismiss
    let store: LibraryStore
    let target: RemoteModelBindingTarget
    let onSaved: () -> Void

    @State private var profiles = [RemoteModelProfile]()
    @State private var selectedID: String?
    @State private var error: String?
    @State private var saving = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Configure Model").font(.system(size: 17, weight: .semibold))
                    Text("\(target.model) · \(target.protocolName)")
                        .font(.system(size: 11.5)).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            Text("Destination: \(target.destination)")
                .font(.system(size: 10.5, weight: .medium, design: .monospaced)).textSelection(.enabled)
            Text("This binds only \(target.id) to a model profile stored in Agent Gateway. The model profile's Keychain credential stays outside the binding file.")
                .font(.system(size: 11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)

            if let error { Label(error, systemImage: "exclamationmark.triangle.fill").font(.system(size: 11.5)).foregroundStyle(.red) }
            if profiles.isEmpty {
                ContentUnavailableView(error == nil ? "No matching model profiles" : "Stored models unavailable", systemImage: "cpu",
                                       description: Text(error ?? "Create a provider and model for \(target.model) at \(target.destination) in Capabilities → Models → Manage Providers, then return here."))
                    .frame(maxWidth: .infinity, minHeight: 150)
                HStack {
                    Spacer()
                    Button("Open Capabilities") {
                        store.library.category = .models
                        store.route = .library
                        dismiss()
                    }
                        .buttonStyle(LiquidPrimaryStyle())
                }
            } else {
                List(profiles, selection: $selectedID) { profile in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(profile.title).font(.system(size: 12.5, weight: .medium))
                        Text("\(profile.protocolName) · \(profile.id)")
                            .font(.system(size: 10.5)).foregroundStyle(.secondary)
                    }
                    .tag(profile.id)
                }
                .listStyle(.inset)
                .frame(minHeight: 140, maxHeight: 260)
                HStack {
                    Spacer()
                    Button("Save Binding") { save() }
                        .buttonStyle(LiquidPrimaryStyle())
                        .disabled(selectedID == nil || saving)
                }
            }
        }
        .padding(20)
        .frame(width: 500).liquidSheet()
        .frame(minHeight: 285)
        .task { loadProfiles() }
    }

    private func loadProfiles() {
        do {
            profiles = try store.gateway.remoteModelProfiles(model: target.model, protocolName: target.protocolName)
            if let current = profiles.first(where: { $0.id == target.currentProfileID }) { selectedID = current.id }
            else { selectedID = profiles.first?.id }
        } catch let caught { error = caught.localizedDescription }
    }

    private func save() {
        guard let selectedID else { return }
        saving = true
        defer { saving = false }
        do {
            _ = try store.gateway.bindRemoteModel(hostID: target.id, profileID: selectedID,
                                                  model: target.model, protocolName: target.protocolName)
            error = nil
            onSaved()
            dismiss()
        } catch let caught { error = caught.localizedDescription }
    }
}
