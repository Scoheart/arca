import SwiftUI

struct WorkbenchTurn: View {
    let record: RequestHistoryRecord
    var running = false
    var isLatest = true
    var retry: (() -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(record.prompt)
                .folioType(.body).lineSpacing(4)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(13)
                .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                .accessibilityIdentifier("request.sentPrompt")

            if let activities = record.activities, !activities.isEmpty {
                AgentTrace(activities: activities, running: running)
            }
            if running {
                HStack(spacing: 8) {
                    ArcaStatusDot(status: .active)
                    Text(progressLabel).folioType(.telemetry)
                }
                .foregroundStyle(ArcaTheme.secondary)
                .accessibilityIdentifier("request.waiting")
            }
            if let reasoning = record.reasoning {
                ReasoningDisclosure(text: reasoning)
            }
            if !record.response.isEmpty {
                ReplyText(text: record.response, sources: record.sources ?? [])
                    .accessibilityIdentifier(isLatest ? "request.result" : "chat.response.\(record.summary.id)")
            }
            if let sources = record.sources, !sources.isEmpty {
                SourcesList(sources: sources)
            }
            if let error = record.error {
                ArcaNotice(error, tone: record.summary.outcome == .stopped ? .warning : .error)
                    .accessibilityIdentifier(isLatest ? "request.error" : "chat.error.\(record.summary.id)")
            }
            if !running {
                footer
            }
        }
        .foregroundStyle(ArcaTheme.primary)
    }

    private var progressLabel: String {
        if record.summary.runMode == .agent { return "Running tools…" }
        if !record.response.isEmpty { return "Streaming…" }
        return record.reasoning == nil ? "Connecting…" : "Thinking…"
    }

    @ViewBuilder
    private var footer: some View {
        if record.summary.metrics != nil || !record.response.isEmpty || retry != nil {
            HStack(spacing: 6) {
                if let metrics = record.summary.metrics { RunMetrics(metrics: metrics) }
                Spacer(minLength: 0)
                if let retry {
                    Button("Retry", systemImage: "arrow.clockwise", action: retry)
                        .buttonStyle(ArcaActionStyle(.quiet))
                        .accessibilityIdentifier("request.retry")
                }
                if !record.response.isEmpty {
                    ArcaCopyButton(text: record.response, label: "Copy response")
                }
            }
            .overlay(alignment: .top) { ArcaHairline() }
        }
    }
}

struct ReasoningDisclosure: View {
    let text: String
    @State private var expanded = false

    var body: some View {
        DisclosureGroup(isExpanded: $expanded) {
            ReplyText(text: text, sources: [])
                .padding(.top, 8)
                .accessibilityIdentifier("reasoning.content")
        } label: {
            Label("Reasoning", systemImage: "brain")
                .folioType(.control)
                .foregroundStyle(ArcaTheme.secondary)
                .frame(minHeight: ArcaTheme.control, alignment: .leading)
        }
        .padding(.horizontal, 14)
        .padding(.bottom, expanded ? 12 : 0)
        .tint(ArcaTheme.accentText)
        .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
        .accessibilityIdentifier("reasoning.disclosure")
    }
}

struct RunMetrics: View {
    let metrics: RequestHistoryRecord.Metrics

    var body: some View {
        let elapsed = metrics.elapsed.formatted(.number.precision(.fractionLength(2))) + " s"
        let label = metrics.totalTokens.map { elapsed + " · " + $0.formatted() + " tokens" } ?? elapsed
        Text(label).folioType(.telemetry).foregroundStyle(ArcaTheme.tertiary)
    }
}

struct ArcaCopyButton: View {
    let text: String
    let label: String
    @State private var copied = false

    var body: some View {
        ArcaIconButton(symbol: copied ? "checkmark" : "doc.on.doc", label: copied ? "Copied" : label, size: 15) {
            UIPasteboard.general.string = text
            copied = true
        }
        .task(id: copied) {
            guard copied else { return }
            try? await Task.sleep(for: .seconds(1.5))
            if !Task.isCancelled { copied = false }
        }
    }
}

struct AgentTrace: View {
    let activities: [AgentActivity]
    var running = false
    @State private var manualExpansion: Bool?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var expanded: Bool { manualExpansion ?? running }

    var body: some View {
        VStack(spacing: 0) {
            Button {
                let next = !expanded
                withAnimation(reduceMotion ? .easeInOut(duration: 0.15) : .snappy(duration: 0.24, extraBounce: 0)) {
                    manualExpansion = next
                }
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: expanded ? "chevron.down" : "chevron.right")
                        .font(.caption.weight(.semibold)).foregroundStyle(ArcaTheme.tertiary)
                    Text("Tools").folioType(.control)
                    Spacer(minLength: 6)
                    Text(activities.count == 1 ? "1 call" : "\(activities.count) calls")
                        .folioType(.telemetry).foregroundStyle(ArcaTheme.tertiary)
                }
                .folioLedgerRow()
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityValue(expanded ? "Expanded" : "Collapsed")
            .accessibilityIdentifier("agent.tools")

            if expanded {
                ForEach(activities) { item in
                    ArcaHairline()
                    HStack(alignment: .top, spacing: 10) {
                        let status = signal(item.state)
                        Image(systemName: status.icon)
                            .foregroundStyle(status.color).accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(item.title).folioType(.control)
                            Text(item.detail).folioType(.caption).foregroundStyle(ArcaTheme.secondary)
                        }
                    }
                    .folioLedgerRow()
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("agent.activity.\(item.title)")
                }
            }
        }
        .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.cardRadius))
        .overlay {
            RoundedRectangle(cornerRadius: ArcaTheme.cardRadius).strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                .allowsHitTesting(false)
        }
    }

    private func signal(_ state: AgentActivity.State) -> ArcaSignal {
        switch state {
        case .running: .active
        case .completed: .complete
        case .failed: .error
        }
    }
}

struct SourcesList: View {
    let sources: [WebSource]
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ArcaSettingsLabel(text: "Sources")
            LazyVGrid(columns: [GridItem(textSize.isAccessibilitySize ? .flexible() : .adaptive(minimum: 144), spacing: 8)],
                      alignment: .leading, spacing: 8) {
                ForEach(sources) { source in
                    Link(destination: source.url) {
                        HStack(alignment: .top, spacing: 8) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(source.title).folioType(.control).lineLimit(2)
                                if let domain = source.url.host {
                                    Text(domain).folioType(.caption).foregroundStyle(ArcaTheme.secondary).lineLimit(1)
                                }
                            }
                            Spacer(minLength: 0)
                            Image(systemName: "arrow.up.right").font(.caption)
                                .foregroundStyle(ArcaTheme.accentText).accessibilityHidden(true)
                        }
                        .folioLedgerRow()
                        .foregroundStyle(ArcaTheme.primary)
                        .background(ArcaTheme.surface, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
                        .overlay {
                            RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                                .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                                .allowsHitTesting(false)
                        }
                        .contentShape(Rectangle())
                    }
                    .accessibilityIdentifier("agent.source")
                }
            }
        }
    }
}
