import SwiftUI
import GatewayCore

struct RuntimeActivity: View {
    let approvals: Bool
    @State private var rows: [RemoteJSON] = []
    @State private var pending: RemoteJSON?
    @State private var message: String?
    @State private var working = false
    @State private var loaded = false
    private let client = RemoteGatewayClient()

    var body: some View {
        VStack {
            if let message { Text(message).foregroundStyle(.secondary) }
            if !loaded { ProgressView().frame(maxHeight: .infinity) }
            else if rows.isEmpty {
                ContentUnavailableView(approvals ? "No pending approvals" : "No recent sessions",
                                       systemImage: approvals ? "checkmark.shield" : "clock",
                                       description: Text(approvals ? "Sensitive requests stay with the originating client." : "Local and cloud-only sessions on this device."))
            } else {
                List(Array(rows.enumerated()), id: \.offset) { _, row in
                    if approvals { approval(row) } else { session(row) }
                }.scrollContentBackground(.hidden).liquidSurface(16).padding(12)
            }
        }
        .task {
            while !Task.isCancelled {
                await load()
                try? await Task.sleep(for: .seconds(approvals ? 3 : 12))
            }
        }
        .sheet(isPresented: Binding(get: { pending != nil }, set: { if !$0 { pending = nil } })) {
            if let row = pending {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Review command").font(.headline)
                    Text("\(row["host"]?.stringValue ?? "") · \(row["threadId"]?.stringValue ?? "")").textSelection(.enabled)
                    ScrollView { Text(verbatim: row["command"]?.stringValue ?? "").font(.body.monospaced()).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                    HStack {
                        Button("Cancel") { pending = nil }
                        Spacer()
                        Button("Decline", role: .destructive) { decide(row, false) }
                        Button("Allow once") { decide(row, true) }
                    }.disabled(working)
                }.padding(20).frame(width: 450, height: 320).liquidSheet()
            }
        }
    }

    private func approval(_ row: RemoteJSON) -> some View {
        HStack {
            VStack(alignment: .leading) {
                Text(row["host"]?.stringValue ?? "").bold()
                Text(verbatim: row["command"]?.stringValue ?? "").lineLimit(2).font(.body.monospaced())
            }
            Spacer()
            Button("Review…") { pending = row }.disabled(working)
        }.padding(.vertical, 6)
    }

    private func session(_ row: RemoteJSON) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(row["agent"]?.stringValue ?? "").bold()
                Text(row["model"]?.stringValue ?? "").foregroundStyle(.secondary)
                Spacer()
                Text(row["status"]?.stringValue ?? "Idle")
            }
            Text(row["id"]?.stringValue ?? "").font(.caption.monospaced()).textSelection(.enabled)
            HStack {
                if let t = row["updatedAt"]?.intValue { Text(Date(timeIntervalSince1970: TimeInterval(t)), style: .relative) }
                Spacer()
                if let ms = row["durationMs"]?.intValue { Text("Last turn · \(ms) ms") }
                if let tokens = row["tokens"]?.intValue { Text("\(tokens) tokens") }
            }.font(.caption).foregroundStyle(.secondary)
        }.padding(.vertical, 6)
    }

    private func load() async {
        guard !working, pending == nil else { return }
        let op = approvals ? "approvals" : "activity"
        let client = client
        let result = await Task.detached { try? client.request(op: op) }.value
        guard !Task.isCancelled, !working, pending == nil else { return }
        rows = result?.arrayValue ?? []
        message = result?.arrayValue == nil ? "Runtime data unavailable." : nil
        loaded = true
    }

    private func decide(_ row: RemoteJSON, _ accept: Bool) {
        working = true
        let client = client
        Task {
            do {
                try await Task.detached { try client.resolveApproval(row, accept: accept) }.value
                pending = nil
                working = false
                await load()
            } catch {
                pending = nil
                working = false
                rows.removeAll { $0 == row }
                message = "Decision not confirmed. The request may have expired or already been answered."
            }
        }
    }
}
