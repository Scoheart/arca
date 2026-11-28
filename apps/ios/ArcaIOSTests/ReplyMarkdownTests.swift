import Foundation
import XCTest
@testable import ArcaIOS

final class ReplyMarkdownTests: XCTestCase {
    func testCommonMarkAndGFMBlockStructure() {
        let document = parse(#"""
            Section
            =======

            > [!TIP]
            > Outer quote
            >
            > > Inner quote

            3. Third
               - Nested
            4. Fourth

            - [x] Done
            - [ ] Pending
            - Ordinary item

            ---

            | Left | Middle | Right |
            | :--- | :----: | ----: |
            | one \| two | three | **four** |
            """#)

        guard document.blocks.count == 6,
              case .heading(1, let heading) = document.blocks[0],
              case .quote(.tip, let quotes) = document.blocks[1],
              case .quote(nil, let innerQuote) = quotes.last,
              case .paragraph(let innerText) = innerQuote.first,
              case .list(3, ".", _, let ordered) = document.blocks[2],
              case .list(nil, _, _, let tasks) = document.blocks[3],
              case .rule = document.blocks[4],
              case .table(let alignments, let rows) = document.blocks[5] else {
            return XCTFail("Unexpected block structure")
        }
        XCTAssertEqual(heading, [.text("Section")])
        XCTAssertEqual(innerText, [.text("Inner quote")])
        XCTAssertEqual(ordered.count, 2)
        guard case .list(nil, _, _, _) = ordered.first?.blocks.last else {
            return XCTFail("Lost the ordered item's nested list")
        }
        XCTAssertEqual(tasks.map(\.checked), [true, false, nil])
        XCTAssertEqual(alignments, [.leading, .center, .trailing])
        XCTAssertEqual(rows.last?.first, [.text("one | two")])
        XCTAssertEqual(rows.last?.last, [.styled(.strong, [.text("four")])])
    }

    func testMathWithinMarkdownAndChinese() {
        let document = parse(#"""
            **集合 \(A\)**、[链接 $x_y$](https://example.com) 和 $`z_1`$。

            > $$
            > A\times B=\{(1,\text{红})\}
            > $$

            | 名称 | 结果 |
            | --- | --- |
            | 笛卡尔积 | \(a \mid b\) |

            ~~~math
            \frac{2}{3}
            ~~~

            \begin{aligned}
            x &= 1
            \end{aligned}
            """#)

        guard document.blocks.count == 5,
              case .paragraph(let paragraph) = document.blocks[0],
              case .quote(nil, let quote) = document.blocks[1],
              case .equation(let quoted) = quote.first,
              case .table(_, let table) = document.blocks[2],
              case .equation(let fenced) = document.blocks[3],
              case .equation(let environment) = document.blocks[4] else {
            return XCTFail("Lost a math block")
        }
        XCTAssertTrue(paragraph.contains(.styled(.strong, [
            .text("集合 "), .formula(.init(source: "A", display: false)),
        ])))
        XCTAssertTrue(paragraph.contains(.link(URL(string: "https://example.com"), [
            .text("链接 "), .formula(.init(source: "x_y", display: false)),
        ])))
        XCTAssertTrue(paragraph.contains(.formula(.init(source: "z_1", display: false))))
        XCTAssertEqual(quoted.source, #"A\times B=\{(1,\text{红})\}"#)
        XCTAssertEqual(table.last?.last, [.formula(.init(source: #"a \mid b"#, display: false))])
        XCTAssertEqual(fenced.source.trimmingCharacters(in: .newlines), #"\frac{2}{3}"#)
        XCTAssertTrue(environment.source.hasPrefix(#"\begin{aligned}"#))
    }

    func testLiteralSpansCannotConsumeLaterEquations() {
        let document = parse(#"""
            ~~~swift
            let unfinished = "\["
            let literal = "$a$"
            ~~~

            \[ x+y \]

            中文 `$literal$`；金额 $5 到 $12，另有 \$9。最后是 \(x\)。

                \(literal\)
            """#)

        guard document.blocks.count == 4,
              case .code("swift", let fenced) = document.blocks[0],
              case .equation(let equation) = document.blocks[1],
              case .paragraph(let text) = document.blocks[2],
              case .code("", let indented) = document.blocks[3] else { return XCTFail("Lost a code or math block") }
        XCTAssertEqual(fenced, "let unfinished = \"\\[\"\nlet literal = \"$a$\"")
        XCTAssertEqual(equation.source, "x+y")
        XCTAssertEqual(indented, #"\(literal\)"#)
        XCTAssertTrue(text.contains(.code("$literal$")))
        XCTAssertTrue(text.contains(.text("；金额 $5 到 $12，另有 $9。最后是 ")))
        XCTAssertTrue(text.contains(.formula(.init(source: "x", display: false))))
    }

    func testFootnotesReferencesAndProviderCitationsPreserveFormatting() {
        let source = WebSource(url: URL(string: "https://example.com/source")!, title: "Source", start: 0, end: 2)
        let document = ReplyMarkdown(#"""
            事实 **重点**，参见[^second] 和[^first]。另外 ~~旧~~、[说明][docs]、www.example.com。

            [^first]: First definition.

            [^second]: Second definition.

                A second paragraph.

            [docs]: https://example.com/docs
            """#, sources: [source])
        XCTAssertEqual(document.footnotes.count, 2)
        guard case .paragraph(let content) = document.blocks.first,
              case .paragraph(let note) = document.footnotes.first?.first else {
            return XCTFail("Lost the paragraph or footnote ordering")
        }
        XCTAssertEqual(note, [.text("Second definition.")])
        XCTAssertEqual(document.footnotes.first?.count, 2)
        XCTAssertTrue(content.contains(.link(source.url, [.text("[1]")])))
        XCTAssertTrue(content.contains(.styled(.strong, [.text("重点")])))
        XCTAssertTrue(content.contains(.styled(.strike, [.text("旧")])))
        XCTAssertTrue(content.contains(.link(URL(string: "https://example.com/docs"), [.text("说明")])))
        XCTAssertTrue(content.contains(.link(URL(string: "http://www.example.com"), [.text("www.example.com")])))
        XCTAssertEqual(content.compactMap { inline in
            if case .footnote(let number) = inline { return number }
            return nil
        }, [1, 2])
    }

    func testStreamingAndVerbatimContentRemainReadable() {
        let document = parse(#"""
            第一行\#u{20}\#u{20}
            第二行<br>第三行

            <script>let raw = "$x$";</script>

            未闭合：\[
            """#)
        guard case .paragraph(let paragraph) = document.blocks.first,
              case .verbatim(let html) = document.blocks.dropFirst().first,
              case .paragraph(let pending) = document.blocks.last else { return XCTFail("Missing partial content") }
        XCTAssertEqual(paragraph, [.text("第一行"), .lineBreak, .text("第二行"), .lineBreak, .text("第三行")])
        XCTAssertTrue(html.contains(#""$x$""#))
        XCTAssertFalse(pending.isEmpty)
        let unfinishedFence = parse("~~~~mermaid\nA --> B")
        guard case .code("mermaid", "A --> B") = unfinishedFence.blocks.first else { return XCTFail("Missing open fence") }
    }

    private func parse(_ value: String) -> ReplyMarkdown {
        ReplyMarkdown(value, sources: [])
    }
}
