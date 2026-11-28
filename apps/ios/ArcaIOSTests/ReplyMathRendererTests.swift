import XCTest
@testable import ArcaIOS

final class ReplyMathRendererTests: XCTestCase {
    func testMultiplicationImmediatelyAfterDigitsUsesTimesGlyphs() async throws {
        let svg = await ReplyMathRenderer.typeset(.init(source: #"2\times3\times4=24"#, display: false))
        let markup = try XCTUnwrap(svg)
        XCTAssertEqual(markup.components(separatedBy: #"data-c="D7""#).count - 1, 2)
        XCTAssertFalse(markup.contains(#"data-c="5C""#))
    }

    func testProductWithNumericLowerBoundRenders() async throws {
        let formula = ReplyMarkdown.Formula(source: #"""
            |A_1\times\cdots\times A_n|=\prod_{i=1}^{n}|A_i|
            =|A_1|\times\cdots\times|A_n|.
            """#, display: true)
        let svg = await ReplyMathRenderer.typeset(formula)
        let markup = try XCTUnwrap(svg)
        XCTAssertTrue(markup.contains(#"data-c="220F""#))
        XCTAssertFalse(markup.contains(#"data-mml-node="merror""#))
        let bitmap = await ReplyMathRenderer.render(formula, xHeight: 8, scale: 2)
        let rendered = try XCTUnwrap(bitmap)
        XCTAssertGreaterThan(rendered.image.size.width, 0)
        XCTAssertGreaterThan(rendered.image.size.height, 30)
    }
}
