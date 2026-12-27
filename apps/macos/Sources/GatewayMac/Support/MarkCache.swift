import AppKit
import GatewayCore
import SwiftUI

struct Mark {
    var icon: NSImage?
    var relief: NSImage?
    private static let graphite = NSColor(calibratedRed: 0.26, green: 0.27, blue: 0.30, alpha: 1)
    var tint = Mark.graphite {
        didSet { joint = JointInk(tint: tint) }
    }
    private(set) var joint = JointInk(tint: Mark.graphite)
    func color(white: Double = 0, black: Double = 0) -> Color {
        let neutral = tint.blended(withFraction: white, of: .white) ?? tint
        return Color(nsColor: neutral.blended(withFraction: black, of: .black) ?? neutral)
    }
}

@MainActor final class MarkCache {
    private let root: URL
    private var values = [String: Mark]()
    private var pending: [String: Task<NSImage?, Never>] = [:]
    private var missing = Set<String>()
    private let finished = NSCache<NSString, NSImage>()
    private let emblems: URL?

    init(folder: String = "agents", resources: URL = WorkspaceReader.local().resources) {
        root = resources.appending(path: folder)
        emblems = folder == "agents" ? resources.appending(path: "emblems") : nil
        finished.countLimit = 16
        finished.totalCostLimit = 28 * 1024 * 1024
    }

    func mark(_ name: String) -> Mark {
        var mark: Mark
        if let cached = values[name] {
            mark = cached
        } else {
            mark = Self.loadBadge(name, root: root)
            values[name] = mark
        }
        mark.relief = finished.object(forKey: artKey(name) as NSString)
        return mark
    }

    // Decode only the next cards outside the fan. Never overwrite a value
    // loaded synchronously if the user arrived before the prefetch completed.
    func prepareBadges(_ names: [String]) async {
        for name in names where values[name] == nil {
            guard !Task.isCancelled else { return }
            let mark = await Self.prepareBadge(name, root: root)
            if values[name] == nil { values[name] = mark }
        }
    }

    @concurrent private static func prepareBadge(_ name: String, root: URL) async -> sending Mark {
        loadBadge(name, root: root)
    }

    nonisolated private static func loadBadge(_ name: String, root: URL) -> Mark {
        guard let image = source(name, root: root), image.size.width > 0, image.size.height > 0 else {
            return Mark()
        }
        var mark = Mark(icon: badge(image))
        let n = 32
        guard let data = pixels(image, n: n) else { return mark }
        var pigments = [Int: (Int, Int, Int, Int)]()
        for i in 0..<(n*n) {
            let p = i*4
            guard data[p+3] > 170 else { continue }
            let r = Int(data[p]), g = Int(data[p+1]), b = Int(data[p+2])
            let key = (r >> 5)*64 + (g >> 5)*8 + (b >> 5)
            if max(r,g,b) - min(r,g,b) < 28 { continue }
            let prev = pigments[key] ?? (0,0,0,0)
            pigments[key] = (prev.0+r, prev.1+g, prev.2+b, prev.3+1)
        }
        if let color = pigments.values.max(by: { ($0.3, $0.0, $0.1, $0.2) < ($1.3, $1.0, $1.1, $1.2) }), color.3 > n*n/240 {
            let divisor = CGFloat(color.3)*255
            mark.tint = NSColor(calibratedRed: CGFloat(color.0)/divisor, green: CGFloat(color.1)/divisor,
                                blue: CGFloat(color.2)/divisor, alpha: 1)
        }
        return mark
    }

    func joint(_ name: String) -> JointInk {
        values[name]?.joint ?? mark(name).joint
    }

    nonisolated private static func badge(_ image: NSImage) -> NSImage {
        // Do not upsample an existing bitmap and then shrink it a second time.
        if let bitmap = image.representations.first as? NSBitmapImageRep,
           max(bitmap.pixelsWide, bitmap.pixelsHigh) <= 192 { return image }
        guard let cg = render(image, size: 192)?.makeImage() else { return image }
        // A fractional or very large SVG viewBox can cause AppKit to create
        // another representation at screen scale when asked for the CGImage.
        let side = min(192, ceil(max(image.size.width, image.size.height)))
        return NSImage(cgImage: cg, size: NSSize(width: side, height: side))
    }

    nonisolated private static func render(_ image: NSImage, size: Int, viewport: CGRect? = nil) -> CGContext? {
        guard let context = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8,
                                      bytesPerRow: size * 4, space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        NSGraphicsContext.saveGraphicsState()
        defer { NSGraphicsContext.restoreGraphicsState() }
        NSGraphicsContext.current = NSGraphicsContext(cgContext: context, flipped: false)
        NSGraphicsContext.current?.imageInterpolation = .high
        let box = viewport ?? CGRect(x: 0, y: 0, width: size, height: size)
        let scale = box.width / max(image.size.width, image.size.height)
        let target = CGSize(width: image.size.width * scale, height: image.size.height * scale)
        image.draw(in: CGRect(x: box.midX - target.width/2, y: box.midY - target.height/2,
                              width: target.width, height: target.height))
        return context
    }

    nonisolated private static func pixels(_ image: NSImage, n: Int, viewport: CGRect? = nil) -> [UInt8]? {
        guard let context = render(image, size: n, viewport: viewport),
              let data = context.data?.assumingMemoryBound(to: UInt8.self) else { return nil }
        return withExtendedLifetime(context) {
            Array(UnsafeBufferPointer(start: data, count: n * n * 4))
        }
    }

    nonisolated private static func source(_ name: String, root: URL) -> NSImage? {
        guard !name.isEmpty, !name.contains("/") else { return nil }
        return ["svg", "png", "ico"].lazy.compactMap { ext in
            NSImage(contentsOf: root.appending(path: name + "." + ext))
        }.first
    }

    // A regional badge can have a folded corner or a different color.
    // Share only identical symbol geometry, never the badge or its tint.
    private func artKey(_ name: String) -> String {
        guard emblems != nil else { return name }
        switch name {
        case "qoder-cn", "qoder-cli-cn": return "qoder-desktop"
        case "qwenwork-cn": return "qwenwork"
        default: return name
        }
    }

    func artwork(_ name: String) async -> NSImage? {
        guard !Task.isCancelled, !name.isEmpty, !name.contains("/") else { return nil }
        let key = artKey(name)
        if let cached = finished.object(forKey: key as NSString) { return cached }
        if missing.contains(key) { return nil }
        if let existing = pending[key] { return await existing.value }
        let work = Task { @MainActor () -> NSImage? in
            let vector = self.emblems.flatMap { NSImage(contentsOf: $0.appending(path: key + ".svg")) }
            guard let source = vector ?? Self.source(key, root: self.root) ?? (name == key ? nil : Self.source(name, root: self.root)),
                  source.size.width > 0, source.size.height > 0,
                  let sample = Self.pixels(source, n: 128) else { return nil }
            let symbol = vector != nil
            let style = self.emblems == nil ? "" : key
            let raster = await Task.detached(priority: .userInitiated) {
                EmblemRaster(name: style, sample: sample, size: 128, standalone: symbol)
            }.value
            guard let data = Self.pixels(source, n: EmblemRaster.resolution, viewport: raster.viewport) else { return nil }
            let bitmap = await Task.detached(priority: .userInitiated) {
                raster.draw(data)
            }.value
            guard let bitmap else { return nil }
            return NSImage(cgImage: bitmap, size: NSSize(width: bitmap.width, height: bitmap.height))
        }
        pending[key] = work
        let result = await work.value
        pending[key] = nil
        if let result {
            finished.setObject(result, forKey: key as NSString, cost: Int(result.size.width * result.size.height) * 4)
        } else {
            missing.insert(key)
        }
        return result
    }
}

struct AgentGlyph: View {
    let agent: Agent
    let cache: MarkCache
    var size: CGFloat = 32
    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size*0.245, style: .continuous).fill(.white)
                .shadow(color: .black.opacity(0.12), radius: size*0.09, y: size*0.05)
            if let image = cache.mark(agent.logo).icon {
                Image(nsImage: image).resizable().interpolation(.high).scaledToFit().padding(size*0.105)
            } else {
                Text(String(agent.name.prefix(1))).font(.system(size: size*0.54,weight:.bold)).foregroundStyle(.black)
            }
        }.frame(width: size,height: size).accessibilityHidden(true)
    }
}
