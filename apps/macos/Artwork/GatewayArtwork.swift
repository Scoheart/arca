// From apps/macos: swift Artwork/GatewayArtwork.swift [optional-preview-directory]
// AgentGateway.png is the only master. The app and toolbar share the resulting ICNS.
import AppKit
import ImageIO
import SwiftUI

private func artwork(_ master: CGImage, pixels: Int) throws -> Data {
    guard let ctx = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8,
                              bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
    else { throw CocoaError(.fileWriteUnknown) }

    let scale = CGFloat(pixels) / 1024
    ctx.scaleBy(x: scale, y: scale)
    let bounds = CGRect(x: 100, y: 100, width: 824, height: 824)
    let plate = RoundedRectangle(cornerRadius: 185, style: .continuous).path(in: bounds).cgPath
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -13 * scale), blur: 27 * scale,
                  color: CGColor(gray: 0, alpha: 0.22))
    ctx.setFillColor(CGColor(gray: 1, alpha: 1))
    ctx.addPath(plate)
    ctx.fillPath()
    ctx.restoreGState()

    ctx.saveGState()
    ctx.addPath(plate)
    ctx.clip()
    ctx.interpolationQuality = .high
    ctx.draw(master, in: bounds)
    ctx.restoreGState()
    ctx.addPath(plate)
    ctx.setLineWidth(2)
    ctx.setStrokeColor(CGColor(gray: 0, alpha: 0.09))
    ctx.strokePath()

    guard let image = ctx.makeImage(),
          let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
    else { throw CocoaError(.fileWriteUnknown) }
    return png
}

private func export() throws {
    let files = FileManager.default
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    let input = root.appendingPathComponent("AgentGateway.png")
    guard let source = CGImageSourceCreateWithURL(input as CFURL, nil),
          let master = CGImageSourceCreateImageAtIndex(source, 0, nil), master.width == master.height
    else { throw CocoaError(.fileReadCorruptFile, userInfo: [NSURLErrorKey: input]) }

    let folder = files.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).iconset")
    try files.createDirectory(at: folder, withIntermediateDirectories: false)
    defer { try? files.removeItem(at: folder) }
    let previews = CommandLine.arguments.dropFirst().first.map { URL(fileURLWithPath: $0) }
    if let previews { try files.createDirectory(at: previews, withIntermediateDirectories: true) }
    for size in [16, 32, 128, 256, 512] {
        for factor in [1, 2] {
            let png = try artwork(master, pixels: size * factor)
            let suffix = factor == 1 ? "" : "@2x"
            try png.write(to: folder.appendingPathComponent("icon_\(size)x\(size)\(suffix).png"))
            if let previews, factor == 1, [32, 128, 512].contains(size) {
                try png.write(to: previews.appendingPathComponent("AgentGateway-\(size).png"))
            }
        }
    }
    let tool = Process()
    tool.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
    tool.arguments = ["-c", "icns", "-o", root.appendingPathComponent("AgentGateway.icns").path, folder.path]
    try tool.run()
    tool.waitUntilExit()
    if tool.terminationStatus != 0 { exit(tool.terminationStatus) }
}

try export()
