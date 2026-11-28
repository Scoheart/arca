import Foundation
import Observation

struct RequestHistoryRecord: Codable {
    enum Outcome: String, Codable {
        case sent, completed, failed, stopped

        var label: String? {
            switch self {
            case .sent: "Sent"
            case .completed: nil
            case .failed: "Failed"
            case .stopped: "Stopped"
            }
        }
    }

    struct Summary: Codable, Identifiable {
        let id: UUID
        let sentAt: Date
        let title: String
        let provider: String
        let model: String
        let mode: RunMode?
        let connectionID: UUID?
        let origin: String?
        let providerKind: String?
        let protocolKind: ModelProtocol?
        let conversationID: UUID?
        var outcome: Outcome
        var metrics: Metrics?

        var runMode: RunMode { mode ?? .request }
    }

    struct Metrics: Codable {
        let elapsed: TimeInterval
        let totalTokens: Int?
    }

    var summary: Summary
    let prompt: String
    var response = ""
    var reasoning: String?
    var error: String?
    var activities: [AgentActivity]?
    var sources: [WebSource]?

    init(connection: ProviderConnection, origin: String, model: String, prompt: String, kind: ModelProtocol,
         mode: RunMode, conversationID: UUID?) {
        summary = Summary(id: UUID(), sentAt: Date(),
            title: String(prompt.trimmingCharacters(in: .whitespacesAndNewlines).prefix(100)),
            provider: connection.name, model: model, mode: mode, connectionID: connection.id, origin: origin,
            providerKind: connection.providerKind, protocolKind: kind, conversationID: conversationID,
            outcome: .sent)
        self.prompt = prompt
    }

    func finished(_ outcome: Outcome, content: ProviderText, error: String? = nil, answer: Answer? = nil,
                  activities: [AgentActivity] = [], sources: [WebSource] = []) -> Self {
        var record = self
        record.summary.outcome = outcome
        record.response = content.text
        record.reasoning = content.reasoning.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : content.reasoning
        record.error = error
        record.summary.metrics = answer.map { Metrics(elapsed: $0.elapsed, totalTokens: $0.usage.total) }
        record.activities = activities.isEmpty ? nil : activities
        record.sources = sources.isEmpty ? nil : sources
        return record
    }
}

@MainActor
@Observable
final class RequestHistory {
    private(set) var entries: [RequestHistoryRecord.Summary] = []
    private(set) var issue: String?
    private(set) var revision = 0
    private var directory: URL?

    private struct StoredSummary: Decodable {
        let summary: RequestHistoryRecord.Summary
    }

    struct Row: Identifiable {
        let latest: RequestHistoryRecord.Summary
        let title: String
        let count: Int

        var id: UUID { latest.conversationID ?? latest.id }
    }

    var rows: [Row] {
        let groups = Dictionary(grouping: entries, by: { $0.conversationID ?? $0.id })
        var presented = Set<UUID>()
        return entries.compactMap { entry in
            let id = entry.conversationID ?? entry.id
            guard presented.insert(id).inserted, let group = groups[id] else { return nil }
            return Row(latest: entry, title: group.last?.title ?? entry.title, count: group.count)
        }
    }

    init() {
        let files = FileManager.default
        do {
            let support = try files.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                        appropriateFor: nil, create: true)
            let folder = support.appendingPathComponent("RequestHistory", isDirectory: true)
            try files.createDirectory(at: folder, withIntermediateDirectories: true)
            directory = folder
            let decoder = JSONDecoder()
            for file in try files.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil,
                                                       options: [.skipsHiddenFiles]) where file.pathExtension == "json" {
                do {
                    let entry = try decoder.decode(StoredSummary.self, from: Data(contentsOf: file)).summary
                    guard file.deletingPathExtension().lastPathComponent == entry.id.uuidString else {
                        throw CocoaError(.fileReadCorruptFile)
                    }
                    entries.append(entry)
                } catch {
                    issue = "Some history entries could not be read."
                }
            }
            entries.sort { $0.sentAt > $1.sentAt }
        } catch {
            issue = "Request history is unavailable."
        }
    }

    func save(_ record: RequestHistoryRecord) {
        guard let directory else { return }
        let file = Self.file(for: record.summary.id, in: directory)
        do {
            try JSONEncoder().encode(record).write(to: file, options: [.atomic, .completeFileProtection])
            if let index = entries.firstIndex(where: { $0.id == record.summary.id }) {
                entries[index] = record.summary
            } else {
                entries.insert(record.summary, at: 0)
            }
            revision += 1
        } catch {
            issue = "A request could not be saved to history."
        }
    }

    func matchingRowIDs(_ query: String) async -> Set<UUID> {
        let scan = Task.detached(priority: .userInitiated) { [entries, directory] in
            var matches = Set<UUID>()
            for entry in entries {
                guard !Task.isCancelled else { return matches }
                if entry.title.localizedCaseInsensitiveContains(query)
                    || entry.provider.localizedCaseInsensitiveContains(query)
                    || entry.model.localizedCaseInsensitiveContains(query) {
                    matches.insert(entry.conversationID ?? entry.id)
                }
            }
            guard let directory else { return matches }
            for entry in entries {
                guard !Task.isCancelled else { return matches }
                let rowID = entry.conversationID ?? entry.id
                guard !matches.contains(rowID), let record = Self.readRecord(entry.id, in: directory) else { continue }
                if record.prompt.localizedCaseInsensitiveContains(query)
                    || record.response.localizedCaseInsensitiveContains(query) {
                    matches.insert(rowID)
                }
            }
            return matches
        }
        return await withTaskCancellationHandler {
            await scan.value
        } onCancel: {
            scan.cancel()
        }
    }

    func load(_ id: UUID) throws -> RequestHistoryRecord {
        guard let directory, let record = Self.readRecord(id, in: directory) else {
            throw ArcaError.message("Could not open this history entry.")
        }
        return record
    }

    func loadChat(_ conversationID: UUID) throws -> ChatSession {
        let turns = try entries.reversed().filter { $0.conversationID == conversationID }.map { try load($0.id) }
        guard let connectionID = turns.first?.summary.connectionID else {
            throw ArcaError.message("Could not open this conversation.")
        }
        return ChatSession(id: conversationID, connectionID: connectionID,
                           origin: turns.first?.summary.origin, turns: turns)
    }

    private nonisolated static func readRecord(_ id: UUID, in directory: URL) -> RequestHistoryRecord? {
        let file = file(for: id, in: directory)
        guard let record = try? JSONDecoder().decode(RequestHistoryRecord.self, from: Data(contentsOf: file)),
              record.summary.id == id else { return nil }
        return record
    }

    private nonisolated static func file(for id: UUID, in directory: URL) -> URL {
        directory.appendingPathComponent(id.uuidString).appendingPathExtension("json")
    }
}
