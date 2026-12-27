import AppKit
import Testing
@testable import GatewayMac

@MainActor
@Test func variantArtKeepsOriginalBadgeButIsolatesTheHighResolutionMark() async throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    let icons = root.appending(path: "agents")
    try FileManager.default.createDirectory(at: icons, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: root) }
    // The badge and canonical mark deliberately have different aspect ratios.
    let badge = #"<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128"><rect width="128" height="128" fill="white"/><circle cx="64" cy="64" r="45" fill="black"/></svg>"#
    let mark = #"<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200"><rect width="200" height="200" rx="44" fill="white"/><rect x="30" y="65" width="140" height="70" fill="black"/></svg>"#
    try mark.write(to: icons.appending(path: "qoder-desktop.svg"), atomically: true, encoding: .utf8)
    let cache = MarkCache(resources: root)
    for name in ["qoder-cn", "qoder-cli-cn"] {
        try badge.write(to: icons.appending(path: name + ".svg"), atomically: true, encoding: .utf8)
        let badgeImage = try #require(cache.mark(name).icon)
        let surface = await cache.artwork(name)
        let background = try #require(surface)
        #expect(badgeImage.size.width == 128)
        #expect(background.size.width > 500)
        #expect(abs(background.size.width / background.size.height - 2) < 0.05)
        #expect(cache.mark(name).icon === badgeImage)
    }
}

@MainActor
@Test func twoToneArtworkRetainsTheSeamAndIgnoresTheDarkTile() async throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    let icons = root.appending(path: "agents")
    try FileManager.default.createDirectory(at: icons, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: root) }
    let mark = ##"<svg xmlns="http://www.w3.org/2000/svg" width="180" height="180"><rect width="180" height="180" rx="30" fill="#111113"/><rect x="30" y="40" width="60" height="100" fill="white"/><rect x="90" y="40" width="60" height="100" fill="#2ADB5C"/></svg>"##
    try mark.write(to: icons.appending(path: "qoder.svg"), atomically: true, encoding: .utf8)
    let surface = await MarkCache(resources: root).artwork("qoder")
    let image = try #require(surface)
    #expect(image.size.width > 500)
    #expect(abs(image.size.width / image.size.height - 1.2) < 0.02)
    let cg = try #require(image.cgImage(forProposedRect: nil, context: nil, hints: nil))
    let bitmap = NSBitmapImageRep(cgImage: cg)
    let seam = try #require(bitmap.colorAt(x: bitmap.pixelsWide / 2, y: bitmap.pixelsHigh / 2))
    #expect(seam.alphaComponent > 0.65)
}

@MainActor
@Test func transparentInkIsNotMistakenForAnOpaqueTile() async throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let icons = root.appending(path: "agents")
    try FileManager.default.createDirectory(at: icons, withIntermediateDirectories: true)
    let mark = #"<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><path fill="black" fill-rule="evenodd" d="M12,0 L23,6 L23,18 L12,24 L1,18 L1,6 Z M8,8 L16,8 L16,16 L8,16 Z"/></svg>"#
    try mark.write(to: icons.appending(path: "solid.svg"), atomically: true, encoding: .utf8)
    let cache = MarkCache(resources: root)
    let surface = await cache.artwork("solid")
    let image = try #require(surface)
    #expect(image.size.height >= 544)
    let cg = try #require(image.cgImage(forProposedRect: nil, context: nil, hints: nil))
    let bitmap = NSBitmapImageRep(cgImage: cg)
    #expect(bitmap.colorAt(x: cg.width / 2, y: cg.height / 2)!.alphaComponent == 0)
    #expect(bitmap.colorAt(x: cg.width / 4, y: cg.height / 2)!.alphaComponent > 0.08)
}

@MainActor
@Test func smallVectorBadgeAndInsetArtHaveIndependentPixelBudgets() async throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let icons = root.appending(path: "agents")
    try FileManager.default.createDirectory(at: icons, withIntermediateDirectories: true)
    let mark = #"<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16" fill="white" rx="3"/><rect x="5" y="6" width="6" height="4" fill="black"/></svg>"#
    try mark.write(to: icons.appending(path: "inset.svg"), atomically: true, encoding: .utf8)
    let cache = MarkCache(resources: root)
    let icon = try #require(cache.mark("inset").icon)
    let cg = try #require(icon.cgImage(forProposedRect: nil, context: nil, hints: nil))
    #expect(cg.width >= 128)
    let surface = await cache.artwork("inset")
    let image = try #require(surface)
    #expect(image.size.width >= 544)
    #expect(abs(image.size.width / image.size.height - 1.5) < 0.06)
    #expect(cache.mark("inset").icon === icon)
}

@MainActor
@Test func dedicatedVectorDoesNotReplaceBadgeOrProvider() async throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let square = #"<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128"><circle cx="64" cy="64" r="58" fill="red"/></svg>"#
    let symbol = #"<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="black"/></svg>"#
    for folder in ["agents", "emblems", "providers"] {
        let dir = root.appending(path: folder)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try (folder == "emblems" ? symbol : square).write(to: dir.appending(path: "demo.svg"), atomically: true, encoding: .utf8)
    }
    let cache = MarkCache(resources: root)
    let first = await cache.artwork("demo")
    let logo = try #require(first)
    #expect(abs(logo.size.width / logo.size.height - 2) < 0.05)
    #expect(cache.mark("demo").icon?.size.width == 128)
    let provider = await MarkCache(folder: "providers", resources: root).artwork("demo")
    #expect(provider?.size.width == provider?.size.height)
    #expect(cache.mark("demo").relief === logo)
}

@MainActor
@Test func smallBitmapBadgeSkipsTheExtraScalingPass() throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let icons = root.appending(path: "agents")
    try FileManager.default.createDirectory(at: icons, withIntermediateDirectories: true)
    let bitmap = try #require(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 128, pixelsHigh: 128,
                                              bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                              colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
    let png = try #require(bitmap.representation(using: .png, properties: [:]))
    try png.write(to: icons.appending(path: "badge.png"))
    let image = try #require(MarkCache(resources: root).mark("badge").icon)
    let cg = try #require(image.cgImage(forProposedRect: nil, context: nil, hints: nil))
    #expect(cg.width == 128)
}

@MainActor
@Test func largeFractionalViewBoxDoesNotInflateBadgeCache() throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let icons = root.appending(path: "agents")
    try FileManager.default.createDirectory(at: icons, withIntermediateDirectories: true)
    let mark = #"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 841.9 595.3"><rect width="841.9" height="595.3" fill="black"/></svg>"#
    try mark.write(to: icons.appending(path: "paper.svg"), atomically: true, encoding: .utf8)
    let icon = try #require(MarkCache(resources: root).mark("paper").icon)
    #expect(icon.size.width <= 192)
    let cg = try #require(icon.cgImage(forProposedRect: nil, context: nil, hints: nil))
    #expect(cg.width == 192)
}

@MainActor
@Test func approachingCardsKeepTheirOriginalBadgeAndPigmentReady() async throws {
    let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let folder = root.appending(path: "agents")
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let image = #"<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><circle cx="32" cy="32" r="30" fill="blue"/></svg>"#
    try image.write(to: folder.appending(path: "blue.svg"), atomically: true, encoding: .utf8)
    let bitmap = try #require(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1024, pixelsHigh: 1024,
                                               bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
    let bytes = try #require(bitmap.bitmapData)
    for i in 0..<(1024 * 1024) {
        bytes[i*4] = 244; bytes[i*4+1] = 97; bytes[i*4+2] = 53; bytes[i*4+3] = 255
    }
    let png = try #require(bitmap.representation(using: .png, properties: [:]))
    try png.write(to: folder.appending(path: "large.png"))
    let cache = MarkCache(resources: root)
    let baseline = MarkCache(resources: root).mark("large")
    await cache.prepareBadges(["large", "blue", "large"])
    // No more disk reads are possible while the hand is moving.
    try FileManager.default.removeItem(at: folder)
    let large = cache.mark("large")
    let icon = try #require(large.icon)
    #expect(icon.size == baseline.icon?.size)
    #expect(large.joint == baseline.joint)
    #expect(large.joint.red > large.joint.blue)
    #expect(cache.mark("blue").joint.blue > 0.7)
    #expect(cache.mark("blue").icon != nil)
    await cache.prepareBadges(["large"])
    #expect(cache.mark("large").icon === icon)
}
