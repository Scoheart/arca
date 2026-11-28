import Foundation
import cmark_gfm
import cmark_gfm_extensions

struct ReplyMarkdown {
    private typealias Node = UnsafeMutablePointer<cmark_node>

    struct Formula: Hashable, Sendable {
        let source: String
        let display: Bool

        var delimited: String { display ? "\\[\(source)\\]" : "\\(\(source)\\)" }
    }

    enum Style: Hashable {
        case emphasis, strong, strike
    }

    indirect enum Inline: Hashable {
        case text(String)
        case code(String)
        case lineBreak
        case styled(Style, [Inline])
        case link(URL?, [Inline])
        case image(URL?, alt: String)
        case formula(Formula)
        case footnote(Int)
    }

    struct ListItem {
        let checked: Bool?
        let blocks: [Block]
    }

    enum ColumnAlignment {
        case leading, center, trailing
    }

    enum Alert: String {
        case note, tip, important, warning, caution
    }

    indirect enum Block {
        case paragraph([Inline])
        case heading(Int, [Inline])
        case quote(Alert?, [Block])
        case list(start: Int?, delimiter: String, tight: Bool, items: [ListItem])
        case code(language: String, text: String)
        case table(alignments: [ColumnAlignment], rows: [[[Inline]]])
        case equation(Formula)
        case image(URL?, alt: String, link: URL?)
        case rule
        case verbatim(String)
    }

    let blocks: [Block]
    let footnotes: [[Block]]

    init(_ text: String, sources: [WebSource]) {
        let source = text.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
        let prepared = Self.prepare(source, with: sources)
        guard let root = Self.parse(prepared.text) else {
            blocks = [.verbatim(text)]
            footnotes = []
            return
        }
        defer { cmark_node_free(root) }

        let decoder = Decoder(formulas: prepared.formulas)
        let definitions = Self.children(root).filter { cmark_node_get_type($0) == CMARK_NODE_FOOTNOTE_DEFINITION }
        blocks = decoder.blocks(root)
        footnotes = definitions.map { decoder.blocks($0) }
    }

    private static func parse(_ text: String) -> Node? {
        cmark_gfm_core_extensions_ensure_registered()
        let options = CMARK_OPT_FOOTNOTES | CMARK_OPT_VALIDATE_UTF8 | CMARK_OPT_SOURCEPOS
        guard let parser = cmark_parser_new(options) else { return nil }
        defer { cmark_parser_free(parser) }
        for name in ["autolink", "strikethrough", "table", "tasklist"] {
            if let syntax = cmark_find_syntax_extension(name) {
                cmark_parser_attach_syntax_extension(parser, syntax)
            }
        }
        cmark_parser_feed(parser, text, text.utf8.count)
        return cmark_parser_finish(parser)
    }

    private static func children(_ node: Node) -> [Node] {
        var result: [Node] = []
        var child = cmark_node_first_child(node)
        while let current = child {
            result.append(current)
            child = cmark_node_next(current)
        }
        return result
    }

    private static func kind(_ node: Node) -> String {
        String(cString: cmark_node_get_type_string(node))
    }

    private static func literal(_ node: Node) -> String {
        cmark_node_get_literal(node).map { String(cString: $0) } ?? ""
    }

    private static func destination(_ node: Node) -> String {
        cmark_node_get_url(node).map { String(cString: $0) } ?? ""
    }

    private struct Decoder {
        let formulas: [String: Formula]

        func blocks(_ node: Node) -> [Block] {
            children(node).flatMap(block)
        }

        private func block(_ node: Node) -> [Block] {
            switch cmark_node_get_type(node) {
            case CMARK_NODE_PARAGRAPH:
                return paragraph(inlines(node))
            case CMARK_NODE_HEADING:
                return [.heading(Int(cmark_node_get_heading_level(node)), inlines(node))]
            case CMARK_NODE_BLOCK_QUOTE:
                var content = blocks(node)
                let alert = Self.extractAlert(from: &content)
                return [.quote(alert, content)]
            case CMARK_NODE_LIST:
                let start = cmark_node_get_list_type(node) == CMARK_ORDERED_LIST
                    ? Int(cmark_node_get_list_start(node)) : nil
                let items = children(node).map { item in
                    ListItem(checked: kind(item) == "tasklist"
                             ? cmark_gfm_extensions_get_tasklist_item_checked(item) : nil,
                             blocks: blocks(item))
                }
                let delimiter = cmark_node_get_list_delim(node) == CMARK_PAREN_DELIM ? ")" : "."
                return [.list(start: start, delimiter: delimiter,
                              tight: cmark_node_get_list_tight(node) != 0, items: items)]
            case CMARK_NODE_CODE_BLOCK:
                let info = cmark_node_get_fence_info(node).map { String(cString: $0) } ?? ""
                let language = String(info.split(whereSeparator: \.isWhitespace).first ?? "")
                let text = literal(node)
                if language.lowercased() == "math", !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    return [.equation(.init(source: text, display: true))]
                }
                // cmark includes a structural newline after the last line.
                return [.code(language: language, text: text.hasSuffix("\n") ? String(text.dropLast()) : text)]
            case CMARK_NODE_THEMATIC_BREAK:
                return [.rule]
            case CMARK_NODE_HTML_BLOCK:
                return [.verbatim(literal(node))]
            case CMARK_NODE_FOOTNOTE_DEFINITION:
                return []
            default:
                guard kind(node) == "table" else { return blocks(node) }
                let count = Int(cmark_gfm_extensions_get_table_columns(node))
                let alignments = cmark_gfm_extensions_get_table_alignments(node)
                let columns = (0..<count).map { index -> ColumnAlignment in
                    switch alignments?[index] {
                    case UInt8(ascii: "c"): return .center
                    case UInt8(ascii: "r"): return .trailing
                    default: return .leading
                    }
                }
                return [.table(alignments: columns, rows: children(node).map { row in
                    children(row).map { inlines($0) }
                })]
            }
        }

        private func paragraph(_ inlines: [Inline]) -> [Block] {
            if inlines.count == 1 {
                if case .image(let url, let alt) = inlines[0] {
                    return [.image(url, alt: alt, link: nil)]
                }
                if case .link(let link, let label) = inlines[0], label.count == 1,
                   case .image(let url, let alt) = label[0] {
                    return [.image(url, alt: alt, link: link)]
                }
            }
            var result: [Block] = []
            var pending: [Inline] = []
            for inline in inlines {
                if case .formula(let formula) = inline, formula.display {
                    if case .lineBreak = pending.last { pending.removeLast() }
                    if !pending.isEmpty { result.append(.paragraph(pending)) }
                    pending.removeAll(keepingCapacity: true)
                    result.append(.equation(formula))
                } else if case .lineBreak = inline, pending.isEmpty, !result.isEmpty {
                    continue
                } else {
                    pending.append(inline)
                }
            }
            if !pending.isEmpty { result.append(.paragraph(pending)) }
            return result
        }

        private func inlines(_ node: Node, detectLinks: Bool = true) -> [Inline] {
            children(node).flatMap { child -> [Inline] in
                switch cmark_node_get_type(child) {
                case CMARK_NODE_TEXT:
                    let value = literal(child)
                    return detectLinks ? Self.autolinks(in: value) : [.text(value)]
                case CMARK_NODE_CODE: return [.code(literal(child))]
                case CMARK_NODE_SOFTBREAK, CMARK_NODE_LINEBREAK: return [.lineBreak]
                case CMARK_NODE_EMPH: return [.styled(.emphasis, inlines(child, detectLinks: detectLinks))]
                case CMARK_NODE_STRONG: return [.styled(.strong, inlines(child, detectLinks: detectLinks))]
                case CMARK_NODE_LINK:
                    let label = inlines(child, detectLinks: false)
                    if label.count == 1, case .text(let text) = label[0],
                       let labelNode = cmark_node_first_child(child),
                       cmark_node_get_start_column(child) == cmark_node_get_start_column(labelNode),
                       cmark_node_get_end_column(child) == cmark_node_get_end_column(labelNode) {
                        let normalized = Self.autolinks(in: text)
                        if normalized.count > 1 { return normalized }
                    }
                    return [.link(URL(string: destination(child)), label)]
                case CMARK_NODE_IMAGE:
                    let address = destination(child)
                    if let formula = formulas[address] { return [.formula(formula)] }
                    return [.image(URL(string: address), alt: Self.plainText(inlines(child, detectLinks: false)))]
                case CMARK_NODE_FOOTNOTE_REFERENCE:
                    return Int(literal(child)).map { [.footnote($0)] } ?? []
                case CMARK_NODE_HTML_INLINE:
                    let text = literal(child)
                    let breakTags = ["<br>", "<br/>", "<br />"]
                    return [breakTags.contains(text.lowercased()) ? .lineBreak : .text(text)]
                default:
                    if kind(child) == "strikethrough" { return [.styled(.strike, inlines(child, detectLinks: detectLinks))] }
                    return [.text(literal(child))]
                }
            }
        }

        private static let linkDetector = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue)
        private static let linkPunctuation = Set("。、，！？；：）】》”’")

        // GFM's autolink extension only recognizes ASCII punctuation at URL boundaries.
        private static func autolinks(in text: String) -> [Inline] {
            guard (text.contains(".") || text.contains("@")),
                  text.contains(where: { linkPunctuation.contains($0) }),
                  let linkDetector else { return [.text(text)] }
            var inlines: [Inline] = []
            var cursor = text.startIndex
            for match in linkDetector.matches(in: text, range: NSRange(text.startIndex..., in: text)) {
                guard let url = match.url, let span = Range(match.range, in: text) else { continue }
                let label = String(text[span])
                let lowercased = label.lowercased()
                guard ["http://", "https://", "www."].contains(where: { lowercased.hasPrefix($0) })
                          || url.scheme == "mailto" else { continue }
                if cursor < span.lowerBound { inlines.append(.text(String(text[cursor..<span.lowerBound]))) }
                inlines.append(.link(url, [.text(label)]))
                cursor = span.upperBound
            }
            if cursor < text.endIndex { inlines.append(.text(String(text[cursor...]))) }
            return inlines
        }

        private static func plainText(_ inlines: [Inline]) -> String {
            inlines.map { inline in
                switch inline {
                case .text(let text), .code(let text): return text
                case .lineBreak: return " "
                case .styled(_, let label), .link(_, let label): return plainText(label)
                case .image(_, let alt): return alt
                case .formula(let formula): return formula.source
                case .footnote(let number): return "[\(number)]"
                }
            }.joined()
        }

        private static func extractAlert(from blocks: inout [Block]) -> Alert? {
            guard case .paragraph(var first) = blocks.first,
                  case .text(let text) = first.first,
                  text.hasPrefix("[!"), text.hasSuffix("]"),
                  first.count == 1 || first[1] == .lineBreak,
                  let alert = Alert(rawValue: text.dropFirst(2).dropLast().lowercased()) else { return nil }
            first.removeFirst(min(first.count, 2))
            if first.isEmpty { blocks.removeFirst() }
            else { blocks[0] = .paragraph(first) }
            return alert
        }
    }

    // Shield LaTeX before CommonMark consumes escapes or treats TeX characters as markup.
    private static let formulaPattern = try! NSRegularExpression(pattern: #"""
        (?x)
        (?<![\\$]) \$  \x60 (?<github>[^\r\n]+?) \x60 \$(?![\d$])
        | (?<!\\) \\\[ (?<bracket>[\s\S]+?) (?<!\\) \\\]
        | (?<!\\) \\\( (?<paren>[^\r\n]+?) (?<!\\) \\\)
        | (?<![\\$]) \$\$ (?!\$) (?<block>[\s\S]+?) (?<![\\$]) \$\$ (?!\$)
        | (?<![\\$/]) \$ (?![\s$\x60]) (?<inline>(?:\\[^\r\n]|[^$\\\r\n])+?) (?<![\s\\]) \$(?![\d$])
        | (?<!\\) (?<environment>\\begin\{(?<name>align\*?|aligned|alignat\*?|gather\*?|gathered|equation\*?|multline\*?|matrix|pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|cases|split)\} [\s\S]+? \\end\{\k<name>\})
        """#)

    private struct Edit {
        let span: Range<String.Index>
        let replacement: String
    }

    private struct ProtectedSpan {
        let span: Range<String.Index>
        let inlineCode: Bool
    }

    private static func prepare(
        _ source: String, with sources: [WebSource]
    ) -> (text: String, formulas: [String: Formula]) {
        let hasMath = source.contains("$") || source.contains("\\(") || source.contains("\\[")
            || source.contains("\\begin{")
        guard hasMath || !sources.isEmpty else { return (source, [:]) }

        let protected = protectedSpans(in: source)
        var prefix = "arca-math://reply/"
        while source.contains(prefix) { prefix += "local/" }
        var edits: [Edit] = []
        var formulas: [String: Formula] = [:]
        if hasMath {
            var search = NSRange(source.startIndex..., in: source)
            let limit = NSMaxRange(search)
            while let match = formulaPattern.firstMatch(in: source, options: .withTransparentBounds, range: search) {
                search = NSRange(location: NSMaxRange(match.range), length: limit - NSMaxRange(match.range))
                guard let span = Range(match.range, in: source) else { continue }
                let github = match.range(withName: "github").location != NSNotFound
                if let blocked = protected.first(where: {
                    $0.span.overlaps(span) &&
                        !(github && $0.inlineCode && span.lowerBound < $0.span.lowerBound
                          && $0.span.upperBound < span.upperBound)
                }) {
                    // An opener in literal code can otherwise consume a later valid closing delimiter.
                    let next = blocked.span.contains(span.lowerBound) ? blocked.span.upperBound : source.index(after: span.lowerBound)
                    search = NSRange(next..., in: source)
                    continue
                }
                let groups = ["github", "bracket", "paren", "block", "inline", "environment"]
                guard let name = groups.first(where: { match.range(withName: $0).location != NSNotFound }),
                      let contentRange = Range(match.range(withName: name), in: source) else { continue }
                let display = ["bracket", "block", "environment"].contains(name)
                let contents = formulaSource(source[contentRange], in: source, at: span.lowerBound)
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                guard !contents.isEmpty else { continue }
                let link = prefix + String(formulas.count)
                formulas[link] = .init(source: contents, display: display)
                edits.append(.init(span: span, replacement: "![Equation](<\(link)>)"))
            }
        }

        for (index, citation) in sources.enumerated() {
            guard ["http", "https"].contains(citation.url.scheme?.lowercased() ?? ""),
                  let start = citation.start, let end = citation.end, start >= 0, end > start,
                  let position = source.index(source.startIndex, offsetBy: end, limitedBy: source.endIndex),
                  !protected.contains(where: { $0.span.lowerBound <= position && position <= $0.span.upperBound }),
                  !edits.contains(where: { $0.span.contains(position) }) else { continue }
            let label = #"\["# + String(index + 1) + #"\]"#
            edits.append(.init(span: position..<position,
                               replacement: " [\(label)](<\(citation.url.absoluteString)>)"))
        }

        var output = ""
        var cursor = source.startIndex
        for edit in edits.sorted(by: { $0.span.lowerBound < $1.span.lowerBound }) {
            output += source[cursor..<edit.span.lowerBound] + edit.replacement
            cursor = edit.span.upperBound
        }
        output += source[cursor...]
        return (output, formulas)
    }

    private static func formulaSource(_ contents: Substring, in source: String, at start: String.Index) -> String {
        guard contents.contains("\n") else { return String(contents) }
        let lineStart = source[..<start].lastIndex(of: "\n").map { source.index(after: $0) } ?? source.startIndex
        var prefix = source[lineStart..<start]
        var quotes = 0
        while let stripped = stripQuote(prefix) {
            quotes += 1
            prefix = stripped
        }
        guard quotes > 0 else { return String(contents) }
        let lines = contents.split(separator: "\n", omittingEmptySubsequences: false)
        return ([String(lines[0])] + lines.dropFirst().map { line in
            var text = line
            for _ in 0..<quotes {
                guard let stripped = stripQuote(text) else { break }
                text = stripped
            }
            return String(text)
        }).joined(separator: "\n")
    }

    private static func stripQuote(_ line: Substring) -> Substring? {
        let trimmed = line.drop(while: { $0 == " " || $0 == "\t" })
        guard trimmed.first == ">" else { return nil }
        let rest = trimmed.dropFirst()
        return rest.first == " " || rest.first == "\t" ? rest.dropFirst() : rest
    }

    private static func protectedSpans(in source: String) -> [ProtectedSpan] {
        guard let root = parse(source) else { return [] }
        defer { cmark_node_free(root) }
        guard let iterator = cmark_iter_new(root) else { return [] }
        defer { cmark_iter_free(iterator) }

        let utf8 = source.utf8
        let starts = [0] + utf8.enumerated().compactMap { offset, byte in byte == 10 ? offset + 1 : nil }

        func position(line: Int32, column: Int32) -> String.Index? {
            guard line > 0, Int(line) <= starts.count, column >= 0 else { return nil }
            let offset = starts[Int(line) - 1] + Int(column)
            guard offset <= utf8.count else { return nil }
            return String.Index(utf8.index(utf8.startIndex, offsetBy: offset), within: source)
        }

        var spans: [ProtectedSpan] = []
        var event = cmark_iter_next(iterator)
        while event != CMARK_EVENT_DONE {
            if event == CMARK_EVENT_ENTER, let node = cmark_iter_get_node(iterator) {
                let type = cmark_node_get_type(node)
                switch type {
                case CMARK_NODE_CODE, CMARK_NODE_CODE_BLOCK, CMARK_NODE_HTML_BLOCK,
                     CMARK_NODE_HTML_INLINE, CMARK_NODE_LINK, CMARK_NODE_IMAGE:
                    if let start = position(line: cmark_node_get_start_line(node), column: cmark_node_get_start_column(node) - 1),
                       let end = position(line: cmark_node_get_end_line(node), column: cmark_node_get_end_column(node)),
                       start < end {
                        // A link label can contain math. Only protect its destination.
                        let lowerBound: String.Index
                        if type == CMARK_NODE_LINK, source[start] == "[",
                           let last = cmark_node_last_child(node),
                           let labelEnd = position(line: cmark_node_get_end_line(last), column: cmark_node_get_end_column(last)),
                           labelEnd < end, let closing = source[labelEnd..<end].firstIndex(of: "]") {
                            lowerBound = source.index(after: closing)
                        } else {
                            lowerBound = start
                        }
                        if lowerBound < end {
                            spans.append(.init(span: lowerBound..<end, inlineCode: type == CMARK_NODE_CODE))
                        }
                    }
                default: break
                }
            }
            event = cmark_iter_next(iterator)
        }
        return spans
    }
}
