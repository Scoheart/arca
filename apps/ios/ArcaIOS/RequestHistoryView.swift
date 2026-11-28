import SwiftUI

struct RequestHistoryPanel: View {
    let history: RequestHistory
    let close: () -> Void
    let newChat: () -> Void
    let allowNewChat: Bool
    let open: (RequestHistory.Row) -> Void
    var activeConversationID: UUID? = nil
    var inspect: ((RequestHistory.Row) -> Void)? = nil

    private struct Search: Equatable {
        let query: String
        let revision: Int
    }

    private struct SearchResult {
        let search: Search
        let rowIDs: Set<UUID>
    }

    @Environment(\.calendar) private var calendar
    @Environment(\.dynamicTypeSize) private var textSize
    @State private var query = ""
    @State private var searchResult: SearchResult?

    var body: some View {
        let search = Search(query: query.trimmingCharacters(in: .whitespacesAndNewlines), revision: history.revision)
        VStack(spacing: 0) {
            if let issue = history.issue {
                ArcaNotice(issue, tone: .warning)
                    .padding(.horizontal, ArcaTheme.gutter)
                    .padding(.top, 12)
            }
            historyContent(search)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .folioBar(.top) {
            VStack(spacing: 0) {
                header
                ArcaSearchField("Search history", text: $query, identifier: "history.search")
                    .padding(.horizontal, ArcaTheme.gutter)
                    .padding(.bottom, 12)
            }
        }
        .folioBar(.bottom) {
            newChatButton
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, ArcaTheme.gutter)
                .padding(.vertical, 8)
        }
        .foregroundStyle(ArcaTheme.primary)
        .task(id: search) {
            guard !search.query.isEmpty, !history.entries.isEmpty else {
                searchResult = nil
                return
            }
            do {
                try await Task.sleep(for: .milliseconds(150))
            } catch {
                return
            }
            let rowIDs = await history.matchingRowIDs(search.query)
            guard !Task.isCancelled else { return }
            searchResult = SearchResult(search: search, rowIDs: rowIDs)
        }
    }

    private var header: some View {
        HStack(spacing: 8) {
            Text("History").folioType(.display).accessibilityAddTraits(.isHeader)
            Spacer(minLength: 0)
            ArcaIconButton(symbol: "xmark", label: "Close History", size: 14, glass: true, action: close)
                .accessibilityIdentifier("history.close")
        }
        .padding(.horizontal, ArcaTheme.gutter)
        .padding(.vertical, 8)
    }

    private var newChatButton: some View {
        Button(action: newChat) {
            Label("New Chat", systemImage: "square.and.pencil")
                .foregroundStyle(ArcaTheme.onAccent)
        }
        .folioAction(.primary)
        .disabled(!allowNewChat)
        .accessibilityIdentifier("history.newChat")
    }

    @ViewBuilder
    private func historyContent(_ search: Search) -> some View {
        let rows = history.rows
        if !rows.isEmpty, !search.query.isEmpty, searchResult?.search != search {
            ProgressView {
                Text("Searching history…").folioType(.control).foregroundStyle(ArcaTheme.secondary)
            }
            .tint(ArcaTheme.accent)
        } else {
            let visible = search.query.isEmpty ? rows : rows.filter { searchResult?.rowIDs.contains($0.id) == true }
            if !visible.isEmpty {
                historyList(visible)
            } else if search.query.isEmpty {
                ArcaEmptyState(title: "No History Yet")
            } else {
                ArcaEmptyState(title: "No Matching Records", actionTitle: "Clear Search") { query = "" }
            }
        }
    }

    private func historyList(_ rows: [RequestHistory.Row]) -> some View {
        let today = calendar.startOfDay(for: .now)
        let grouped = Dictionary(grouping: rows) { Period(date: $0.latest.sentAt, today: today, calendar: calendar) }
        return ScrollView {
            LazyVStack(alignment: .leading, spacing: 20) {
                ForEach(Period.allCases, id: \.self) { period in
                    if let group = grouped[period] {
                        Section {
                            ForEach(group) { row in
                                historyRow(row, period: period)
                            }
                        } header: {
                            ArcaSettingsLabel(text: period.rawValue)
                        }
                    }
                }
            }
            .padding(ArcaTheme.gutter)
        }
        .scrollDismissesKeyboard(.interactively)
    }

    private func historyRow(_ row: RequestHistory.Row, period: Period) -> some View {
        let entry = row.latest
        let isCurrent = activeConversationID != nil && entry.conversationID == activeConversationID
        return Button {
            open(row)
        } label: {
            HStack(alignment: .top, spacing: 8) {
                Group {
                    if isCurrent {
                        Circle().fill(ArcaTheme.accent).frame(width: 6, height: 6)
                            .accessibilityHidden(true)
                    } else {
                        ArcaStatusDot(status: entry.outcome.historySignal)
                    }
                }
                .padding(.top, 7)
                VStack(alignment: .leading, spacing: 4) {
                    Text(row.title.isEmpty ? "Untitled" : row.title)
                        .folioType(.body)
                        .foregroundStyle(ArcaTheme.primary)
                        .lineLimit(textSize.isAccessibilitySize ? nil : 2)
                    Text(metadata(for: row, period: period, isCurrent: isCurrent))
                        .folioType(.telemetry)
                        .foregroundStyle(ArcaTheme.secondary)
                    Text("\(entry.model) · \(entry.provider)")
                        .folioType(.telemetry)
                        .foregroundStyle(ArcaTheme.tertiary)
                        .lineLimit(textSize.isAccessibilitySize ? nil : 2)
                        .truncationMode(.middle)
                }
                .multilineTextAlignment(.leading)
            }
            .frame(maxWidth: .infinity, minHeight: ArcaTheme.control, alignment: .leading)
            .padding(.horizontal, 6)
            .background(isCurrent ? ArcaTheme.interactive : Color.clear,
                        in: RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(isCurrent ? .isSelected : [])
        .accessibilityIdentifier("history.item.\(row.id.uuidString)")
        .contextMenu {
            if entry.conversationID != nil, let inspect {
                Button("Inspect Record", systemImage: "doc.text") { inspect(row) }
            }
        }
    }

    private func metadata(for row: RequestHistory.Row, period: Period, isCurrent: Bool) -> String {
        let entry = row.latest
        let isChat = entry.conversationID != nil
        var fields = [isChat ? RunMode.chat.title : entry.runMode.title]
        if isChat {
            fields.append(row.count == 1 ? "1 turn" : "\(row.count.formatted()) turns")
        }
        fields.append(entry.sentAt.formatted(period.dateFormat))
        if !isChat || entry.outcome != .completed { fields.append(entry.outcome.historyLabel) }
        if isCurrent { fields.append("Current chat") }
        return fields.joined(separator: " · ")
    }

    private enum Period: String, CaseIterable {
        case today = "Today"
        case yesterday = "Yesterday"
        case previousWeek = "Previous 7 Days"
        case earlier = "Earlier"

        init(date: Date, today: Date, calendar: Calendar) {
            let age = calendar.dateComponents([.day], from: calendar.startOfDay(for: date), to: today).day ?? 0
            switch age {
            case ...0: self = .today
            case 1: self = .yesterday
            case 2...7: self = .previousWeek
            default: self = .earlier
            }
        }

        var dateFormat: Date.FormatStyle {
            switch self {
            case .today, .yesterday: .dateTime.hour().minute()
            case .previousWeek: .dateTime.month(.abbreviated).day()
            case .earlier: .dateTime.year().month(.abbreviated).day()
            }
        }
    }
}

struct RequestHistoryDetail: View {
    let record: RequestHistoryRecord
    var catalog: ProviderCatalog? = nil
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    metadata
                    VStack(alignment: .leading, spacing: 8) {
                        ArcaSettingsLabel(text: "Prompt")
                        Text(record.prompt)
                            .folioType(.body)
                            .lineSpacing(4)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(14)
                            .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
                            .accessibilityIdentifier("history.prompt")
                    }
                    if let activities = record.activities, !activities.isEmpty {
                        AgentTrace(activities: activities)
                    }
                    if let reasoning = record.reasoning {
                        ReasoningDisclosure(text: reasoning)
                    }
                    response
                    if let sources = record.sources, !sources.isEmpty {
                        SourcesList(sources: sources)
                    }
                }
                .frame(maxWidth: ArcaTheme.readingMax, alignment: .leading)
                .padding(ArcaTheme.gutter)
                .frame(maxWidth: .infinity)
            }
            .folioSheet("Saved Record")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                        .accessibilityIdentifier("history.done")
                }
            }
        }
    }

    private var metadata: some View {
        let summary = record.summary
        let date = summary.sentAt.formatted(.dateTime.year().month(.abbreviated).day().hour().minute())
        return VStack(alignment: .leading, spacing: 6) {
            ArcaTelemetryPill(model: summary.model,
                              protocolName: summary.protocolKind.map { catalog?.label($0) ?? $0.rawValue },
                              providerKind: summary.providerKind, status: summary.outcome.historySignal,
                              providerName: summary.provider)
            Text([summary.runMode.title, date, summary.outcome.historyLabel].joined(separator: " · "))
                .folioType(.telemetry)
                .foregroundStyle(ArcaTheme.secondary)
            if let metrics = summary.metrics { RunMetrics(metrics: metrics) }
        }
    }

    private var response: some View {
        VStack(alignment: .leading, spacing: 8) {
            ArcaSettingsLabel(text: "Response")
            if !record.response.isEmpty {
                ReplyText(text: record.response, sources: record.sources ?? [])
                    .accessibilityIdentifier("history.response")
            }
            if let error = record.error {
                ArcaNotice(error, tone: record.summary.outcome.historySignal)
            } else if record.response.isEmpty {
                Text("No response saved.")
                    .folioType(.body)
                    .foregroundStyle(ArcaTheme.secondary)
            }
        }
    }
}

private extension RequestHistoryRecord.Outcome {
    var historyLabel: String { label ?? "Completed" }

    var historySignal: ArcaSignal {
        switch self {
        case .sent: .idle
        case .completed: .complete
        case .failed: .error
        case .stopped: .warning
        }
    }
}
