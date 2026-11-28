import SwiftUI
import UIKit

struct ReplyText: View {
    let text: String
    let sources: [WebSource]

    @State private var openFootnote: Footnote?

    var body: some View {
        let document = ReplyMarkdown(text, sources: sources)
        VStack(alignment: .leading, spacing: 16) {
            ReplyBlocks(blocks: document.blocks)
            if !document.footnotes.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    ArcaHairline()
                    Text("Footnotes")
                        .folioType(.title)
                        .accessibilityAddTraits(.isHeader)
                    ForEach(document.footnotes.indices, id: \.self) { index in
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text("\(index + 1).").folioType(.body).foregroundStyle(ArcaTheme.secondary)
                            ReplyBlocks(blocks: document.footnotes[index])
                        }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .foregroundStyle(ArcaTheme.primary)
        .tint(ArcaTheme.accentText)
        .textSelection(.enabled)
        .accessibilityElement(children: .contain)
        .environment(\.openURL, OpenURLAction { url in
            if url.scheme == "arca-footnote", url.host == "reply",
               let number = Int(url.lastPathComponent), number > 0,
               document.footnotes.indices.contains(number - 1) {
                openFootnote = Footnote(id: number, blocks: document.footnotes[number - 1])
                return .handled
            }
            return safeReplyLink(url) != nil ? .systemAction : .discarded
        })
        .sheet(item: $openFootnote) { note in
            NavigationStack {
                ScrollView {
                    ReplyBlocks(blocks: note.blocks)
                        .textSelection(.enabled)
                        .padding(ArcaTheme.gutter)
                }
                .folioSheet("Footnote \(note.id)")
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { openFootnote = nil }
                    }
                }
            }
        }
    }

    private struct Footnote: Identifiable {
        let id: Int
        let blocks: [ReplyMarkdown.Block]
    }
}

private func safeReplyLink(_ url: URL?) -> URL? {
    guard let url else { return nil }
    switch url.scheme?.lowercased() {
    case "http", "https": return url.host != nil && url.user == nil && url.password == nil ? url : nil
    case "mailto": return url
    default: return nil
    }
}

private struct ReplyBlocks: View {
    let blocks: [ReplyMarkdown.Block]
    var spacing: CGFloat = 12

    var body: some View {
        VStack(alignment: .leading, spacing: spacing) {
            ForEach(blocks.indices, id: \.self) { index in
                ReplyBlockView(block: blocks[index])
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct ReplyBlockView: View {
    let block: ReplyMarkdown.Block

    @ViewBuilder var body: some View {
        switch block {
        case .paragraph(let inlines):
            ReplyInlineText(inlines)
        case .heading(let level, let inlines):
            ReplyInlineText(inlines, role: level == 1 ? .display : level <= 3 ? .title : .body, weight: .semibold)
                .foregroundStyle(level >= 5 ? ArcaTheme.secondary : ArcaTheme.primary)
                .padding(.top, level <= 2 ? 6 : 2)
                .accessibilityAddTraits(.isHeader)
        case .quote(let alert, let blocks):
            ReplyQuote(alert: alert, blocks: blocks)
        case .list(let start, let delimiter, let tight, let items):
            ReplyList(start: start, delimiter: delimiter, tight: tight, items: items)
        case .code(let language, let text):
            ReplyCode(language: language, text: text)
        case .table(let alignments, let rows):
            ReplyTable(alignments: alignments, rows: rows)
        case .equation(let formula):
            ReplyEquation(formula: formula)
        case .image(let url, let alt, let link):
            ReplyImage(url: url, alt: alt, destination: safeReplyLink(link))
                .id(url)
        case .rule:
            ArcaHairline().padding(.vertical, 5)
        case .verbatim(let value):
            Text(verbatim: value).folioType(.body).lineSpacing(4)
        }
    }
}

private struct ReplyQuote: View {
    let alert: ReplyMarkdown.Alert?
    let blocks: [ReplyMarkdown.Block]

    private var tint: Color {
        switch alert {
        case .tip: return ArcaTheme.success
        case .warning: return ArcaTheme.warning
        case .caution: return ArcaTheme.error
        case .note, .important: return ArcaTheme.accentText
        case nil: return ArcaTheme.hairline
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let alert {
                Text(alert.rawValue.capitalized)
                    .folioType(.control)
                    .foregroundStyle(tint)
                    .accessibilityAddTraits(.isHeader)
            }
            ReplyBlocks(blocks: blocks, spacing: 8)
        }
        .padding(.vertical, alert == nil ? 3 : 10)
        .padding(.horizontal, 12)
        .background(alert == nil ? Color.clear : ArcaTheme.surface)
        .overlay(alignment: .leading) {
            Rectangle().fill(tint).frame(width: 2).accessibilityHidden(true)
        }
    }
}

private struct ReplyList: View {
    let start: Int?
    let delimiter: String
    let tight: Bool
    let items: [ReplyMarkdown.ListItem]

    var body: some View {
        VStack(alignment: .leading, spacing: tight ? 4 : 10) {
            ForEach(items.indices, id: \.self) { index in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    marker(at: index)
                        .frame(minWidth: 20, alignment: .trailing)
                    ReplyBlocks(blocks: items[index].blocks, spacing: tight ? 4 : 10)
                }
            }
        }
        .padding(.leading, 2)
    }

    @ViewBuilder private func marker(at index: Int) -> some View {
        if let checked = items[index].checked {
            Image(systemName: checked ? "checkmark.square.fill" : "square")
                .folioType(.control)
                .foregroundStyle(checked ? ArcaTheme.success : ArcaTheme.secondary)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(checked ? "Completed" : "Incomplete")
                .accessibilityIdentifier("response.markdown.task.\(checked ? "checked" : "unchecked")")
        } else {
            Text(start.map { "\($0 + index)\(delimiter)" } ?? "•")
                .folioType(.body)
                .monospacedDigit()
                .foregroundStyle(ArcaTheme.secondary)
                .accessibilityHidden(start == nil)
        }
    }
}

private struct ReplyTable: View {
    let alignments: [ReplyMarkdown.ColumnAlignment]
    let rows: [[[ReplyMarkdown.Inline]]]

    var body: some View {
        ScrollView(.horizontal) {
            Grid(horizontalSpacing: 0, verticalSpacing: 0) {
                ForEach(rows.indices, id: \.self) { row in
                    GridRow {
                        ForEach(rows[row].indices, id: \.self) { column in
                            cell(rows[row][column], header: row == 0,
                                 alignment: alignments.indices.contains(column) ? alignments[column] : .leading)
                        }
                    }
                    if row < rows.count - 1 {
                        ArcaHairline().gridCellUnsizedAxes(.horizontal)
                    }
                }
            }
            .background { Rectangle().fill(ArcaTheme.surface) }
            .clipShape(RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
            .overlay {
                RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                    .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5)
                    .allowsHitTesting(false)
            }
        }
        .accessibilityIdentifier("response.markdown.table")
    }

    private func cell(_ inlines: [ReplyMarkdown.Inline], header: Bool,
                      alignment: ReplyMarkdown.ColumnAlignment) -> some View {
        let horizontal: HorizontalAlignment = alignment == .center ? .center : alignment == .trailing ? .trailing : .leading
        let text: TextAlignment = alignment == .center ? .center : alignment == .trailing ? .trailing : .leading
        return ReplyInlineText(inlines, weight: header ? .semibold : .regular)
            .multilineTextAlignment(text)
            .frame(minWidth: 64, maxWidth: 216, alignment: Alignment(horizontal: horizontal, vertical: .center))
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background { Rectangle().fill(header ? ArcaTheme.subtle : Color.clear) }
    }
}

private struct ReplyInlineText: View {
    let inlines: [ReplyMarkdown.Inline]
    let weight: Font.Weight

    @ScaledMetric private var size: CGFloat
    @Environment(\.displayScale) private var displayScale
    @State private var images: [ReplyMarkdown.Formula: ReplyMathRenderer.Bitmap] = [:]
    @State private var rendered: RenderRequest?

    init(_ inlines: [ReplyMarkdown.Inline], role: ArcaTextRole = .body, weight: Font.Weight? = nil) {
        self.inlines = inlines
        self.weight = weight ?? role.weight
        _size = ScaledMetric(wrappedValue: role.size, relativeTo: role.relativeTo)
    }

    var body: some View {
        let request = RenderRequest(formulas: Set(Self.formulas(in: inlines)),
                                    xHeight: UIFont.systemFont(ofSize: size).xHeight, scale: displayScale)
        render(inlines)
            .font(.system(size: size, weight: weight))
            .lineSpacing(4)
            .fixedSize(horizontal: false, vertical: true)
            .task(id: request) { await loadImages(request) }
    }

    private func render(_ inlines: [ReplyMarkdown.Inline], link: URL? = nil) -> Text {
        inlines.reduce(Text(verbatim: "")) { result, inline in
            let part: Text
            switch inline {
            case .text(let value): part = linkedText(value, to: link)
            case .code(let value):
                var code = AttributedString(value)
                code.backgroundColor = ArcaTheme.subtle
                code.link = link
                part = Text(code).font(.system(size: size * 0.9, design: .monospaced))
            case .lineBreak: part = Text(verbatim: "\n")
            case .styled(let style, let children):
                let content = render(children, link: link)
                switch style {
                case .emphasis: part = content.italic()
                case .strong: part = content.bold()
                case .strike: part = content.strikethrough()
                }
            case .link(let destination, let children):
                part = render(children, link: safeReplyLink(destination))
            case .image(let url, let alt):
                part = linkedText(alt.isEmpty ? "Image" : alt, to: link ?? safeReplyLink(url))
            case .formula(let formula):
                if let bitmap = images[formula] {
                    part = Text(Image(uiImage: bitmap.image).renderingMode(.template))
                        .baselineOffset(bitmap.baselineOffset)
                        .accessibilityLabel(Text(verbatim: formula.source))
                } else {
                    part = linkedText(formula.delimited, to: link)
                }
            case .footnote(let number):
                part = linkedText("[\(number)]", to: URL(string: "arca-footnote://reply/\(number)"))
                    .font(.system(size: size * 0.75, weight: .semibold))
                    .baselineOffset(size * 0.24)
            }
            return Text("\(result)\(part)")
        }
    }

    private func linkedText(_ value: String, to url: URL?) -> Text {
        guard let url else { return Text(verbatim: value) }
        var text = AttributedString(value)
        text.link = url
        text.foregroundColor = ArcaTheme.accentText
        return Text(text)
    }

    private struct RenderRequest: Hashable {
        let formulas: Set<ReplyMarkdown.Formula>
        let xHeight: CGFloat
        let scale: CGFloat
    }

    private static func formulas(in inlines: [ReplyMarkdown.Inline]) -> [ReplyMarkdown.Formula] {
        inlines.flatMap { inline in
            switch inline {
            case .formula(let formula): return [formula]
            case .styled(_, let children), .link(_, let children): return formulas(in: children)
            default: return []
            }
        }
    }

    @MainActor private func loadImages(_ request: RenderRequest) async {
        let prior = rendered
        let matchingSize = prior?.xHeight == request.xHeight && prior?.scale == request.scale
        var result = matchingSize ? images.filter { request.formulas.contains($0.key) } : [:]
        let missing = request.formulas.subtracting(matchingSize ? prior?.formulas ?? [] : [])
        for formula in missing {
            guard !Task.isCancelled else { return }
            result[formula] = await ReplyMathRenderer.render(formula, xHeight: request.xHeight, scale: request.scale)
        }
        guard !Task.isCancelled else { return }
        images = result
        rendered = request
    }
}

private struct ReplyEquation: View {
    let formula: ReplyMarkdown.Formula
    @ScaledMetric(relativeTo: .body) private var size = ArcaTextRole.body.size
    @Environment(\.displayScale) private var displayScale
    @State private var rendered: (Request, ReplyMathRenderer.Bitmap)?
    @State private var fullSize = false

    var body: some View {
        let request = Request(formula: formula, xHeight: UIFont.systemFont(ofSize: size).xHeight, scale: displayScale)
        Group {
            if let (previous, bitmap) = rendered, previous == request {
                equation(bitmap.image)
            } else {
                Text(verbatim: formula.delimited)
                    .folioType(.code)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity)
        .task(id: request) {
            let bitmap = await ReplyMathRenderer.render(formula, xHeight: request.xHeight, scale: request.scale)
            guard !Task.isCancelled else { return }
            rendered = bitmap.map { (request, $0) }
        }
    }

    private func equation(_ equation: UIImage) -> some View {
        ViewThatFits(in: .horizontal) {
            Image(uiImage: equation)
                .renderingMode(.template)
                .fixedSize()
                .accessibilityLabel("Equation")
                .accessibilityValue(Text(verbatim: formula.source))
                .accessibilityIdentifier("response.markdown.equation.rendered")

            Button {
                fullSize = true
            } label: {
                HStack(spacing: 6) {
                    Image(uiImage: equation).renderingMode(.template).resizable().scaledToFit()
                    Image(systemName: "arrow.up.left.and.arrow.down.right")
                        .font(.system(size: 11))
                        .foregroundStyle(ArcaTheme.secondary)
                }
                .padding(.vertical, 4)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("View full-size equation")
            .accessibilityValue(Text(verbatim: formula.source))
            .accessibilityIdentifier("response.markdown.equation.rendered")
        }
        .sheet(isPresented: $fullSize) {
            NavigationStack {
                ScrollView([.horizontal, .vertical]) {
                    Image(uiImage: equation)
                        .renderingMode(.template)
                        .fixedSize()
                        .padding(ArcaTheme.gutter)
                        .accessibilityLabel(Text(verbatim: formula.source))
                }
                .folioSheet("Equation")
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { fullSize = false }
                    }
                }
            }
        }
    }

    private struct Request: Hashable {
        let formula: ReplyMarkdown.Formula
        let xHeight: CGFloat
        let scale: CGFloat
    }
}

private struct ReplyImage: View {
    let url: URL?
    let alt: String
    let destination: URL?

    @State private var load = false

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            if let url, url.scheme?.lowercased() == "https", url.host != nil {
                if load {
                    AsyncImage(url: url) { phase in
                        switch phase {
                        case .empty: ProgressView().accessibilityLabel("Loading image")
                        case .success(let image):
                            if let destination {
                                Link(destination: destination) { preview(image) }
                            } else {
                                preview(image)
                            }
                        case .failure:
                            Label("Image unavailable", systemImage: "photo")
                        @unknown default: EmptyView()
                        }
                    }
                } else {
                    Button("Load image", systemImage: "photo") { load = true }
                        .buttonStyle(ArcaActionStyle(.quiet))
                }
            } else {
                Image(systemName: "photo").accessibilityHidden(true)
            }
            if !alt.isEmpty { Text(verbatim: alt).folioType(.caption) }
        }
        .foregroundStyle(ArcaTheme.secondary)
    }

    private func preview(_ image: Image) -> some View {
        image.resizable().scaledToFit().frame(maxHeight: 460)
            .clipShape(RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
            .accessibilityLabel(alt.isEmpty ? "Image" : alt)
    }
}

private struct ReplyCode: View {
    let language: String
    let text: String

    private static let tokens = try? NSRegularExpression(
        pattern: #"(?:\/\/|#)[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:class|struct|enum|func|let|var|const|return|if|else|import|await|async|def|for|while|try|throw|true|false|null|nil|SELECT|FROM|WHERE)\b|\b\d+(?:\.\d+)?\b"#)

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                if !language.isEmpty {
                    Text(language).folioType(.telemetry).foregroundStyle(ArcaTheme.tertiary)
                }
                Spacer(minLength: 0)
                ArcaCopyButton(text: text, label: "Copy code")
            }
            .padding(.leading, 12)
            ArcaHairline()
            ScrollView(.horizontal) {
                Text(highlighted).folioType(.code).lineSpacing(3)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: true, vertical: false).padding(12)
                    .accessibilityIdentifier("response.code")
            }
        }
        .background(ArcaTheme.subtle, in: RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius))
        .overlay {
            RoundedRectangle(cornerRadius: ArcaTheme.fieldRadius)
                .strokeBorder(ArcaTheme.hairline, lineWidth: 0.5).allowsHitTesting(false)
        }
    }

    private var highlighted: AttributedString {
        var rendered = AttributedString(text)
        guard text.utf8.count <= 32_768, let regex = Self.tokens else { return rendered }
        for match in regex.matches(in: text, range: NSRange(text.startIndex..., in: text)) {
            guard let span = Range(match.range, in: text),
                  let start = AttributedString.Index(span.lowerBound, within: rendered),
                  let end = AttributedString.Index(span.upperBound, within: rendered) else { continue }
            let token = text[span]
            let color: Color
            if token.hasPrefix("//") || token.hasPrefix("#") { color = ArcaTheme.tertiary }
            else if token.first == "\"" || token.first == "'" { color = ArcaTheme.success }
            else if token.first?.isNumber == true { color = ArcaTheme.warning }
            else { color = ArcaTheme.accentText }
            rendered[start..<end].foregroundColor = color
        }
        return rendered
    }
}
