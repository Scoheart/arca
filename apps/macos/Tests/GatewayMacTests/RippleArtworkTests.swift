import GatewayCore
import SwiftUI
import Testing
@testable import GatewayMac

private func contours(_ path: Path) -> Int {
    var starts = 0
    path.forEach { if case .move = $0 { starts += 1 } }
    return starts
}

@Test func capabilityRipplesAreRecognizableEvenWithTheSameColorAndTiming() {
    let shapes = AssetCategory.allCases.map(RippleArtwork.artwork(for:))
    for (index, shape) in shapes.enumerated() {
        for other in shapes.dropFirst(index + 1) {
            #expect(shape.strokes != other.strokes || shape.glints != other.glints)
        }
    }
    let model = RippleArtwork.artwork(for: .models)
    var edges = 0
    model.strokes.forEach { if case .line = $0 { edges += 1 } }
    #expect(edges == 6)
    let mcp = RippleArtwork.artwork(for: .mcp)
    #expect(contours(mcp.strokes) == 2)
    #expect(mcp.strokes.boundingRect.width > mcp.strokes.boundingRect.height)
    #expect(contours(RippleArtwork.artwork(for: .skills).glints) >= 3)
    #expect(contours(RippleArtwork.artwork(for: .subagents).strokes) == 2)
    #expect(contours(RippleArtwork.artwork(for: .hooks).glints) >= 2)
    #expect(contours(RippleArtwork.artwork(for: .startup).strokes) >= 4)
}

@Test func rippleArtworkStaysClearOfLabelsAndShrinksWithRetiringNodes() {
    for kind in AssetCategory.allCases {
        let art = RippleArtwork.artwork(for: kind)
        let extent = art.strokes.boundingRect.union(art.glints.boundingRect)
        let distance = WirePulse(elapsed: WirePulse.period - 0.1).ripples(for: kind).primary.distance
        let scales = (0...20).map { art.scale(radius: DockNode.fullRadius, distance: distance * Double($0) / 20) }
        #expect(zip(scales, scales.dropFirst()).allSatisfy { $0 < $1 })
        let limit = DockNode.fullRadius + WirePulse.rippleSpread
        let maxScale = art.scale(radius: DockNode.fullRadius, distance: distance)
        let reach = max(extent.width, extent.height) * maxScale / 2
        #expect(reach > 39)
        #expect(max(abs(extent.minY), abs(extent.maxY)) * maxScale <= limit)
        #expect(max(abs(extent.minX), abs(extent.maxX)) * maxScale <= 48)
        #expect(art.scale(radius: 0, distance: distance) == 0)
        #expect(art.scale(radius: 12, distance: distance) == maxScale / 2)
    }
}
