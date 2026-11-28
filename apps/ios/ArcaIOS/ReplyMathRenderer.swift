import MathJaxSwift
import SwiftDraw
import UIKit

enum ReplyMathRenderer {
    struct Bitmap: Sendable {
        let image: UIImage
        let baselineOffset: CGFloat
    }

    private static let queue = DispatchQueue(label: "arca.reply.math", qos: .userInitiated)
    // All MathJax calls use this queue, which owns the JavaScript context.
    private static let mathJax = try? MathJax(preferredOutputFormats: [.svg])
    private static let packages = TeXInputProcessorOptions.Packages.all.filter {
        $0 != TeXInputProcessorOptions.Packages.noerrors &&
        $0 != TeXInputProcessorOptions.Packages.noundefined
    }

    // MathJaxSwift 3.5.0's default uses unescaped dots. They consume characters
    // such as the slash in 2\times3 or the closing brace in \prod_{i=1}.
    private static let numberPattern = #"^(?:[0-9]+(?:\{,\}[0-9]{3})*(?:\.[0-9]*)?|\.[0-9]+)"#

    static func typeset(_ formula: ReplyMarkdown.Formula) async -> String? {
        await onRenderQueue {
            let options = TeXInputProcessorOptions(loadPackages: packages, digits: numberPattern)
            return try? mathJax?.tex2svg(
                formula.source,
                styles: false,
                conversionOptions: ConversionOptions(display: formula.display),
                inputOptions: options
            )
        }
    }

    static func render(_ formula: ReplyMarkdown.Formula, xHeight: CGFloat, scale: CGFloat) async -> Bitmap? {
        guard let svg = await typeset(formula), !Task.isCancelled else { return nil }
        return await onRenderQueue {
            guard let openingTag = svg.range(of: #"<svg\b[^>]*>"#, options: .regularExpression) else { return nil }
            let tag = svg[openingTag]
            guard let width = exValue(in: tag, after: #" width=""#),
                  let height = exValue(in: tag, after: #" height=""#),
                  width > 0, height > 0 else { return nil }
            let size = CGSize(width: width * xHeight, height: height * xHeight)
            guard size.width.isFinite, size.height.isFinite,
                  size.width > 0, size.height > 0 else { return nil }

            // Limit the bitmap resolution while preserving the equation's logical size.
            let bitmapScale = min(scale, 4096 / max(size.width, size.height),
                                  sqrt(4_000_000 / (size.width * size.height)))
            guard bitmapScale.isFinite, bitmapScale > 0,
                  let drawing = SVG(data: Data(withVisibleRules(svg).utf8)) else { return nil }
            let bitmap = drawing.rasterize(size: size, scale: bitmapScale)
            let offset = exValue(in: tag, after: "vertical-align:") ?? 0
            return Bitmap(image: bitmap, baselineOffset: offset * xHeight)
        }
    }

    private static func exValue(in tag: Substring, after prefix: String) -> CGFloat? {
        guard let start = tag.range(of: prefix)?.upperBound,
              let end = tag[start...].range(of: "ex")?.lowerBound,
              let value = Double(tag[start..<end].trimmingCharacters(in: .whitespaces)),
              value.isFinite else { return nil }
        return CGFloat(value)
    }

    private static func withVisibleRules(_ svg: String) -> String {
        // MathJax gives array rules their color and width through CSS.
        // SwiftDraw needs the equivalent presentation attributes.
        svg.replacingOccurrences(
            of: #"<(line|rect)\b(?![^>]*\bstroke=")([^>]*\bdata-(?:line|frame)\b[^>]*?)(/?)>"#,
            with: #"<$1$2 stroke="black" stroke-width="70" fill="none"$3>"#,
            options: .regularExpression
        )
    }

    private static func onRenderQueue<T: Sendable>(_ work: @escaping @Sendable () -> T) async -> T {
        await withCheckedContinuation { continuation in
            queue.async { continuation.resume(returning: work()) }
        }
    }
}
