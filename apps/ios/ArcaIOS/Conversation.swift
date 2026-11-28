import Foundation

enum RunMode: String, CaseIterable, Codable, Identifiable {
    case request, chat, agent

    var id: Self { self }

    var title: String {
        switch self {
        case .request: "Request"
        case .chat: "Chat"
        case .agent: "Agent"
        }
    }
}

struct ConversationMessage {
    enum Role: String {
        case user, assistant
    }

    let role: Role
    let text: String
}

struct ChatSession {
    let id: UUID
    let connectionID: UUID
    let origin: String?
    var turns: [RequestHistoryRecord] = []

    var context: [ConversationMessage] {
        turns.filter { $0.summary.outcome == .completed && !$0.response.isEmpty }.flatMap { turn in
            [ConversationMessage(role: .user, text: turn.prompt),
             ConversationMessage(role: .assistant, text: turn.response)]
        }
    }

    mutating func update(_ record: RequestHistoryRecord) {
        guard id == record.summary.conversationID else { return }
        if let index = turns.firstIndex(where: { $0.summary.id == record.summary.id }) {
            turns[index] = record
        } else {
            turns.append(record)
        }
    }
}

struct AgentActivity: Codable, Identifiable {
    enum State: String, Codable {
        case running, completed, failed
    }

    var id = UUID()
    let title: String
    let detail: String
    let state: State
}

struct WebSource: Codable, Identifiable {
    let url: URL
    let title: String
    var start: Int?
    var end: Int?

    var id: URL { url }
}
