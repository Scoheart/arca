import CoreGraphics
import Foundation
import Testing
@testable import GatewayCore

private let trio: [AssetCategory] = [.models, .mcp, .skills]
private let four = trio + [.startup]
private let six = AssetCategory.allCases

private func dock(_ kinds: [AssetCategory], open: Bool = true, status: String = "Idle", width: Double = 1200) -> DockFrame {
    DockFrame(layout: HandLayout(width: width, height: 710, progress: open ? 1 : 0),
              categories: kinds, summaries: [.mcp: status], counts: [:])
}

@Test func sharedNodesAndWiresMoveTogether() throws {
    for width: Double in [900, 1200] {
        let from = dock(four, width: width)
        let to = dock(six, width: width)
        let half = from.toward(to, progress: 0.5)
        #expect(half.nodes.count == 6)
        for key in four {
            let a = try #require(from[key])
            let b = try #require(to[key])
            let node = try #require(half[key])
            #expect(node.visibility == 1)
            #expect(node.center.x > min(a.center.x, b.center.x))
            #expect(node.center.x < max(a.center.x, b.center.x))
            #expect(node.wireEnd.x == node.center.x)
            #expect(node.wireEnd.y == node.center.y - 24)
        }
    }
}

@Test func extraCapabilitiesRetractAndEnterWithoutReplacingOthers() throws {
    let before = dock(four)
    let after = dock(trio + [.hooks])
    let frame = before.toward(after, progress: 0.5)
    let outgoing = try #require(frame[.startup])
    let incoming = try #require(frame[.hooks])
    #expect(outgoing.visibility < 1 && outgoing.visibility > 0)
    #expect(incoming.visibility < 1 && incoming.visibility > 0)
    #expect(outgoing.center.y < before[.startup]!.center.y)
    #expect(incoming.center.y < after[.hooks]!.center.y)
    #expect(frame[.mcp] == before[.mcp])
    #expect(before.toward(after, progress: 1) == after)
    #expect(before.toward(after, progress: 0) == before)
}

@Test func reversingMidTransitionStartsAtTheVisiblePositions() throws {
    let a = dock(six)
    let b = dock(trio)
    let visible = a.toward(b, progress: 0.41)
    #expect(visible != a && visible != b)
    #expect(visible.toward(a, progress: 0) == visible)
    let next = visible.toward(a, progress: 0.01)
    for node in visible.nodes {
        let continued = try #require(next[node.kind])
        #expect(abs(node.center.x - continued.center.x) < 2)
        #expect(abs(node.visibility - continued.visibility) < 0.025)
    }
}

@Test func foldingAndStatusChangesHaveDistinctPhases() throws {
    let closed = dock(trio, open: false)
    let opened = dock(trio)
    let mid = closed.toward(opened, progress: 0.5)
    #expect(mid.expansion > 0 && mid.expansion < 1)
    #expect(mid[.skills]!.center.y > 2 && mid[.skills]!.center.y < opened[.skills]!.center.y)
    #expect(mid[.skills]!.labelOpacity < 0.5)
    let changed = opened.toward(dock(trio, status: "2 of 3 on"), progress: 0.5)
    #expect(changed[.mcp]!.summaryOpacity < 0.1)
    #expect(changed[.models]!.summaryOpacity == 1)
    #expect(changed[.mcp]!.center == opened[.mcp]!.center)
}

@Test func foldingReachesBarWithoutFinalSnap() throws {
    for kinds in [trio, four, six] {
        let opened = dock(kinds)
        let closed = dock(kinds, open: false)
        let almost = opened.toward(closed, progress: 0.99)
        for end in closed.nodes {
            let node = try #require(almost[end.kind])
            #expect(abs(node.center.x - end.center.x) < 0.5)
            #expect(abs(node.center.y - end.center.y) < 0.5)
        }
    }
}

@Test func reflowLeavesSpaceForIncomingCapabilities() {
    let sets = [trio, four, trio + [.hooks], trio + [.subagents], trio + [.subagents, .hooks], six]
    for width: Double in [900, 1200] {
        for open in [false, true] {
            let layout = HandLayout(width: width, height: width == 900 ? 546 : 766, progress: open ? 1 : 0)
            let frames = sets.map { DockFrame(layout: layout, categories: $0, summaries: [:], counts: [:]) }
            var minimumClearance = Double.infinity
            var closest = ""
            for a in frames {
                for b in frames where a != b {
                    for index in 1..<60 {
                        let frame = a.toward(b, progress: Double(index) / 60)
                        let items = frame.nodes.filter { $0.visibility >= 0.2 }
                        for (i, left) in items.enumerated() {
                            for right in items.dropFirst(i + 1) {
                                let separation = hypot(left.center.x - right.center.x, left.center.y - right.center.y)
                                let clearance = separation - (open ? left.radius + right.radius : 22)
                                if clearance < minimumClearance {
                                    minimumClearance = clearance
                                    closest = "\(a.nodes.map(\.kind)) → \(b.nodes.map(\.kind)) @\(index): \(left.kind), \(right.kind)"
                                }
                            }
                        }
                    }
                }
            }
            #expect(minimumClearance >= 0, "\(width), open \(open), \(closest)")
        }
    }
}

@Test func interruptedReflowDoesNotReviveAHiddenIconInsideAnother() {
    for width: Double in [900, 1200] {
        for open in [false, true] {
            let layout = HandLayout(width: width, height: width == 900 ? 546 : 766, progress: open ? 1 : 0)
            let full = DockFrame(layout: layout, categories: six, summaries: [:], counts: [:])
            let simple = DockFrame(layout: layout, categories: trio, summaries: [:], counts: [:])
            var minDistance = Double.infinity
            var timing = ""
            for stop in [0.17, 0.35, 0.41, 0.50, 0.56, 0.70, 0.82, 0.96] {
                let interrupted = full.toward(simple, progress: stop)
                for i in 1..<60 {
                    let reversed = interrupted.toward(full, progress: Double(i) / 60)
                    let items = reversed.nodes.filter { $0.visibility > 0.2 }
                    for (j, left) in items.enumerated() {
                        for right in items.dropFirst(j + 1) {
                            let gap = hypot(left.center.x - right.center.x, left.center.y - right.center.y)
                                     - (open ? left.radius + right.radius : 22)
                            if gap < minDistance {
                                minDistance = gap
                                timing = "\(stop), \(i): \(left.kind), \(right.kind)"
                            }
                        }
                    }
                }
            }
            #expect(minDistance >= 0, "width \(width), open \(open), \(timing), gap \(minDistance)")
        }
    }
}

@Test func invisibleBranchesLeaveNoGlassOrSeparatorsBehind() throws {
    // OpenCode → Qoder drops a capability while the rest of the hand is moving.
    for open in [true, false] {
        let full = dock(four, open: open)
        let simple = dock(trio, open: open)
        let endOfFade = open ? 0.56 : 0.51
        let lastVisible = try #require(full.toward(simple, progress: endOfFade - 0.02)[.startup])
        #expect(lastVisible.radius < 1)
        let retired = full.toward(simple, progress: 0.60)
        #expect(retired[.startup] == nil)
        #expect(simple.toward(full, progress: 0.2)[.startup] == nil)
        let reversing = retired.toward(full, progress: 0.01)
        #expect(reversing[.startup] == nil)
        #expect(retired.toward(full, progress: 1) == full)
    }
}

@Test func interruptedFoldHasNoEmptyGlassAtAnySample() {
    let full = dock(six)
    let simple = dock(trio)
    let folding = full.toward(dock(six, open: false), progress: 0.3)
    let turning = folding.toward(simple, progress: 0.68)
    for (a, b) in [(full, simple), (folding, simple), (turning, full)] {
        let frames = (0...120).map { a.toward(b, progress: Double($0) / 120) }
        #expect(frames.allSatisfy { $0.nodes.allSatisfy { $0.visibility > 0 && $0.radius > 0 } })
        for kind in six {
            let sizes = frames.map { $0[kind]?.radius ?? 0 }
            let jump = zip(sizes, sizes.dropFirst()).map { abs($0 - $1) }.max() ?? 0
            #expect(jump < 1.1, "radius jumped by \(jump) for \(kind)")
        }
    }
}

@Test func returningBarStaysUnderItsSymbolsUntilTheySettle() {
    for kinds in [trio, four, six] {
        let open = dock(kinds)
        let closed = dock(kinds, open: false)
        // At this phase the bar is still visible. The outer and inner icons
        // differ slightly in height as their wires spread.
        for frame in [open.toward(closed, progress: 0.70), closed.toward(open, progress: 0.30)] {
            for node in frame.nodes {
                #expect(abs(node.center.y - frame.barCenterY) < 4)
            }
        }
        #expect(closed.barCenterY == 2)
    }
}

@Test func wireCanvasContainsThePulseWithoutDrawingBehindTheHand() {
    for width: Double in [900, 1200, 1600] {
        let layout = HandLayout(width: width, height: 725, progress: 1)
        let bounds = layout.wireBounds
        #expect(bounds.minY >= -4)
        #expect(bounds.contains(CGRect(x: -2, y: -2, width: 4, height: 4)))
        let frames = [trio, four, six].map { dock($0, width: width) }
        for a in frames {
            for b in frames {
                for i in 0...50 {
                    for node in a.toward(b, progress: Double(i) / 50).nodes {
                        let p = node.wireEnd
                        #expect(bounds.contains(CGRect(x: p.x - 2, y: p.y - 2, width: 4, height: 4)))
                    }
                }
            }
        }
    }
}

@Test func lightReachesTheButtonAndCanvasFitsTheWholeRipple() {
    // The old pulse was nearly invisible before reaching the glass.
    let contact = WirePulse(elapsed: 1.96)
    #expect(contact.position == 1)
    #expect(contact.opacity > 0.8)
    for width: Double in [900, 1200, 1600] {
        let layout = HandLayout(width: width, height: 710, progress: 1)
        for kinds in [trio, four, six] {
            let frame = dock(kinds, width: width)
            let fits = frame.nodes.allSatisfy { node in
                let r = node.radius + 20 + 1
                return layout.wireBounds.contains(CGRect(x: node.center.x - r, y: node.center.y - r,
                                                         width: r * 2, height: r * 2))
            }
            #expect(fits)
        }
    }
}

@Test func aSingleRippleFollowsContactAndSettlesBeforeTheNextPulse() {
    let samples = (0...Int(WirePulse.period * 240)).map { WirePulse(elapsed: Double($0) / 240) }
    let rings = samples.map { $0.ripples(for: .startup).primary }
    let visible = rings.indices.filter { rings[$0].opacity > 0 }
    #expect(rings.prefix(471).allSatisfy { $0.opacity == 0 })
    let firstHit = WirePulse(elapsed: 2.05).ripples(for: .startup).primary
    #expect(firstHit.opacity > 0.9)
    #expect(WirePulse(elapsed: 2.35).ripples(for: .startup).primary.opacity > 0)
    #expect(samples.indices.suffix(49).allSatisfy { rings[$0].opacity == 0 && samples[$0].opacity == 0 })
    #expect(visible.allSatisfy { samples[$0].position == 1 })
    #expect(zip(visible, visible.dropFirst()).allSatisfy { i, j in
        j == i + 1 && rings[i].progress < rings[j].progress
    })
    let repeatHit = WirePulse(elapsed: WirePulse.period + 2.05).ripples(for: .startup).primary
    #expect(abs(repeatHit.opacity - firstHit.opacity) < 0.0001)
}

@Test func capabilityRipplesHaveDistinctRhythmsOnTheFirstAndLaterPasses() {
    for cycle in [0.0, WirePulse.period * 3] {
        func pulse(_ age: Double) -> WirePulse { WirePulse(elapsed: cycle + 1.96 + age) }
        let impact = pulse(0.10)
        #expect(impact.ripples(for: .mcp).echo?.opacity == 0)
        #expect(impact.ripples(for: .skills).primary.progress > impact.ripples(for: .models).primary.progress)
        let wave = pulse(0.22)
        let mcp = wave.ripples(for: .mcp)
        #expect(mcp.primary.opacity > 0.8)
        #expect((mcp.echo?.opacity ?? 0) > 0.45)
        #expect((mcp.echo?.distance ?? .infinity) < mcp.primary.distance)
        #expect((wave.ripples(for: .subagents).echo?.opacity ?? 0) > 0)
        #expect(wave.ripples(for: .hooks).primary.opacity < wave.ripples(for: .skills).primary.opacity)
        #expect(pulse(0.48).ripples(for: .skills).primary.opacity > 0.5)
        #expect(pulse(0.48).ripples(for: .startup).primary.opacity > 0)
        #expect(pulse(0.67).ripples(for: .models).primary.opacity > 0)
    }
}

@Test func ripplesStayInsideTheCanvasAndAreQuietBetweenPulses() {
    for kind in AssetCategory.allCases {
        for tick in 0...Int(WirePulse.period * 240) {
            let seconds = Double(tick) / 240
            let wave = WirePulse(elapsed: seconds).ripples(for: kind)
            let quiet = seconds <= 1.96 || seconds >= WirePulse.period - 0.2
            for ring in [wave.primary, wave.echo].compactMap({ $0 }) {
                #expect((0...WirePulse.rippleSpread).contains(ring.distance))
                #expect((0...1).contains(ring.opacity))
                if quiet { #expect(ring.opacity == 0) }
            }
        }
    }
}

@Test func ripplesKeepExpandingWhileTheirLongTailFades() {
    #expect(WirePulse.period >= 3.5)
    for kind in AssetCategory.allCases {
        func sample(_ age: Double) -> WirePulse.Ripple {
            WirePulse(elapsed: 1.96 + age).ripples(for: kind).primary
        }
        let crest = sample(0.16)
        let middle = sample(0.55)
        let tail = sample(0.85)
        #expect(crest.opacity > 0.9)
        #expect(middle.opacity > 0.45)
        #expect(tail.opacity > 0.05)
        #expect(crest.distance < middle.distance && middle.distance < tail.distance)
        #expect(tail.distance >= (kind == .hooks ? 11 : 15))
        let fade = (20...150).map { sample(Double($0) / 100).opacity }
        #expect(zip(fade, fade.dropFirst()).allSatisfy { a, b in a >= b && a - b < 0.02 })
        #expect(fade.last == 0)
        if let echo = WirePulse(elapsed: 1.96 + 0.8).ripples(for: kind).echo {
            #expect(echo.opacity > 0.08)
            #expect(echo.distance >= 9)
        }
    }
}
