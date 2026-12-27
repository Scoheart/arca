import AppKit

/// Maps the foreground of a source icon to the glass etching on a card.
/// Colors are premultiplied, including partially covered pixels along curves.
struct EmblemRaster: Sendable {
    enum Ink: Sendable {
        case silhouette, monochrome, dark, light, color, yellow, contrast(Int, Int, Int)

        func coverage(_ r: Int, _ g: Int, _ b: Int, _ a: Int) -> Int {
            switch self {
            case .silhouette: return a
            case .monochrome: return max(0, a - r)
            case .dark: return min(a, max(0, (a - max(r, g, b) - 52) * 2))
            case .light: return min(a, max(0, (min(r, g, b) - 110) * 3))
            case .color: return min(a, max(0, (max(r, g, b) - min(r, g, b) - 34) * 3))
            case .yellow: return min(a, max(0, (r - b - 40) * 3))
            case let .contrast(red, green, blue):
                let difference = max(abs(r - red * a / 255), abs(g - green * a / 255), abs(b - blue * a / 255))
                return min(a, max(0, (difference - 35) * 3))
            }
        }
    }

    static let resolution = 672
    let ink: Ink
    let bounds: CGRect
    let name: String

    init(name: String, sample: [UInt8], size: Int, standalone: Bool = false) {
        self.name = name
        let candidate: Ink = standalone ? .silhouette : Self.ink(name: name, sample: sample, size: size)
        if let rect = Self.bounds(sample, size, candidate) {
            ink = candidate
            bounds = rect
        } else {
            // Never discard a visible single-color symbol as its own background.
            ink = .silhouette
            bounds = Self.bounds(sample, size, .silhouette) ?? CGRect(x: 0, y: 0, width: 1, height: 1)
        }
    }

    private static func ink(name: String, sample: [UInt8], size: Int) -> Ink {
        switch name {
        case "hermes": return .monochrome
        case "boltai", "trae", "qoderwake", "qoderwake-cn", "raycast": return .color
        case "freehand", "lmstudio", "kiro", "openhands", "qwenwork", "qwenwork-cn", "factory-droid",
             "freebuff", "velork", "pi", "cortex-code": return .light
        case "qoder-desktop", "anythingllm", "firebender", "opencode", "open-webui", "continue",
             "rovo-dev", "kilo-code", "kilo-desktop", "mcp-use", "mcp-use-inspector": return .dark
        case "qoderwork-cn": return .contrast(34, 219, 89)
        case "qoderwork", "kimi-code-desktop": return .contrast(255, 255, 255)
        case "codewhale": return .yellow
        case "kimi-code": return .light
        case "qoder": return .contrast(17, 17, 17)
        case "gemini", "cursor", "copilot", "jcode", "openai", "claude": return .silhouette
        default: break
        }
        // Sample the perimeter of a square, not a ring through the middle
        // of the logo. A matte must surround the artwork on all four sides.
        for fraction in [0.055, 0.15, 0.215] {
            let inset = Int(Double(size) * fraction)
            let opposite = size - 1 - inset
            var groups: [Int: Int] = [:]
            var covered = 0
            let range = (inset + 2)..<(opposite - 1)
            for k in range {
                for i in [inset * size + k, opposite * size + k, k * size + inset, k * size + opposite] {
                    let p = 4 * i
                    guard sample[p + 3] > 245 else { continue }
                    covered += 1
                    let key = Int(sample[p] >> 4)*256 + Int(sample[p+1] >> 4)*16 + Int(sample[p+2] >> 4)
                    groups[key, default: 0] += 1
                }
            }
            guard covered > range.count * 3 else { continue }
            if let (key, count) = groups.max(by: { $0.value < $1.value }), count * 10 > range.count * 27 {
                return .contrast((key / 256) * 17, (key / 16 % 16) * 17, (key % 16) * 17)
            }
            break
        }
        return .silhouette
    }

    private static func bounds(_ sample: [UInt8], _ size: Int, _ ink: Ink) -> CGRect? {
        var x0 = size, y0 = size, x1 = 0, y1 = 0
        for i in 0..<(size * size) {
            let p = 4 * i
            guard ink.coverage(Int(sample[p]), Int(sample[p+1]), Int(sample[p+2]), Int(sample[p+3])) > 105 else { continue }
            x0 = min(x0, i % size)
            x1 = max(x1, i % size)
            y0 = min(y0, i / size)
            y1 = max(y1, i / size)
        }
        guard x1 > x0, y1 > y0 else { return nil }
        let n = Double(size)
        return CGRect(x: Double(x0) / n, y: Double(size - y1 - 1) / n,
                      width: Double(x1 - x0 + 1) / n, height: Double(y1 - y0 + 1) / n)
    }

    /// Always rasterize from the original, after measuring the content.
    /// The number of transparent pixels around the icon cannot lower detail.
    var viewport: CGRect {
        let center = CGFloat(Self.resolution) / 2
        let scale = (center * 2 - 16) / max(bounds.width, bounds.height)
        return CGRect(x: center - scale * bounds.midX, y: center - scale * bounds.midY,
                      width: scale, height: scale)
    }

    func draw(_ source: [UInt8]) -> CGImage? {
        let size = Self.resolution
        var mask = [UInt8](repeating: 0, count: size * size)
        var x0 = size, y0 = size, x1 = 0, y1 = 0
        for y in 0..<size {
            if Task.isCancelled { return nil }
            for x in 0..<size {
                let i = y * size + x, p = i * 4
                let a = Int(source[p+3])
                if a == 0 { continue }
                let value = ink.coverage(Int(source[p]), Int(source[p+1]), Int(source[p+2]), a)
                mask[i] = UInt8(value)
                if value < 96 { continue }
                x0 = min(x0, x)
                x1 = max(x1, x)
                y0 = min(y0, y)
                y1 = max(y1, y)
            }
        }
        let width = x1 - x0 + 7, height = y1 - y0 + 7
        guard width > 8, height > 8 else { return nil }
        var output = [UInt8](repeating: 0, count: width * height * 4)
        let halftone = name == "jcode" || name == "hermes"
        let includeSeams = !halftone && name != "gemini"
        for y in max(2, y0 - 3)...min(size - 3, y1 + 3) {
            if Task.isCancelled { return nil }
            for x in max(2, x0 - 3)...min(size - 3, x1 + 3) {
                let i = y * size + x
                let left = i - 2, right = i + 2, above = i - size * 2, below = i + size * 2
                let dx = Int(mask[right]) - Int(mask[left])
                let dy = Int(mask[below]) - Int(mask[above])
                let fill = Int(mask[i])
                if fill == 0 && dx == 0 && dy == 0 { continue }
                var intensity = max(fill / 6, min(215, Int(sqrt(Double(dx*dx + dy*dy)) * 0.87)))
                // Retain internal lines and color seams without treating
                // the transition to a clear pixel as an extra outline.
                if includeSeams && fill > 130 && intensity < 120 {
                    let px = 4 * left, qx = 4 * right, py = 4 * above, qy = 4 * below
                    let delta = max(abs(Int(source[px])-Int(source[qx])), abs(Int(source[py])-Int(source[qy])),
                                    abs(Int(source[px+1])-Int(source[qx+1])), abs(Int(source[py+1])-Int(source[qy+1])),
                                    abs(Int(source[px+2])-Int(source[qx+2])), abs(Int(source[py+2])-Int(source[qy+2])))
                    intensity = max(intensity, min(181, (delta - 12) * 2))
                }
                if halftone { intensity = fill / 2 }
                let target = ((y - y0 + 3) * width + x - x0 + 3) * 4
                let alpha = UInt8(intensity)
                output[target] = alpha
                output[target+1] = alpha
                output[target+2] = alpha
                output[target+3] = alpha
            }
        }
        guard let provider = CGDataProvider(data: Data(output) as CFData) else { return nil }
        return CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: width * 4,
                       space: CGColorSpaceCreateDeviceRGB(),
                       bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                       provider: provider, decode: nil, shouldInterpolate: true, intent: .defaultIntent)
    }
}
