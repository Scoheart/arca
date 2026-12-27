import Foundation
import Testing
@testable import GatewayCore

@Test func deckAndWiresUseTheSameFoldEvenWhenInterrupted() throws {
    for width: Double in [900, 1200] {
        func layout(_ fraction: Double) -> HandLayout {
            HandLayout(width: width, height: width == 900 ? 546 : 766, progress: fraction)
        }
        for categories in [Array(AssetCategory.allCases.prefix(3)), AssetCategory.allCases] {
            let closed = DockFrame(layout: layout(0), categories: categories, summaries: [:], counts: [:])
            let open = DockFrame(layout: layout(1), categories: categories, summaries: [:], counts: [:])
            let part = closed.toward(open, progress: 0.61)
            for (from, to) in [(closed, open), (part, closed), (part, open)] {
                for step in 0...20 {
                    let frame = from.toward(to, progress: Double(step) / 20)
                    let hand = layout(frame.expansion)
                    for (i, node) in frame.nodes.enumerated() {
                        let point = hand.node(i, count: categories.count)
                        try #require(hypot(node.center.x - point.x, node.center.y - point.y) < 0.01)
                        #expect(abs(hand.anchor + hand.cardHeight * 0.5 - hand.joint) < 0.01)
                    }
                }
            }
        }
    }
}

@Test func repeatedClicksPreserveSpeedAndReversalsBrakeWithoutJumping() {
    for sign in [-1, 1] {
        let initial = HandTravel(from: 0, to: sign, at: 15)
        let time = 15 + initial.duration * 0.56
        let dt = 0.0001
        let visible = initial.cursor(at: time)
        let before = (visible - initial.cursor(at: time - dt)) / dt
        for destination in [0, 2 * sign] {
            let next = initial.redirected(to: destination, at: time)
            let after = (next.cursor(at: time + dt) - visible) / dt
            #expect(abs(before - after) < 0.05)
            #expect(abs(visible - next.cursor(at: time)) < 1e-8)
            #expect(abs(next.cursor(at: time + next.duration) - Double(destination)) < 1e-8)
            for step in 0...60 {
                let x = Double(sign) * next.cursor(at: time + next.duration * Double(step) / 60)
                #expect(x >= -0.001 && x <= (destination == 0 ? abs(visible) + 0.05 : 2.001))
            }
        }
    }
}

@Test func nearbySearchWrapsAndDistantSearchDoesNotFlyAcrossTheCatalog() {
    #expect(HandTravel.nearbySlot(0, from: 115, count: 116) == 116)
    #expect(HandTravel.nearbySlot(115, from: 0, count: 116) == -1)
    #expect(HandTravel.nearbySlot(2, from: -116, count: 116) == -114)
    #expect(HandTravel.nearbySlot(70, from: 0, count: 116) == nil)
    #expect(HandTravel.nearbySlot(0, from: 0, count: 0) == nil)
}

@Test func cardInkAndPulseDoNotFlashAtThresholds() {
    let layout = HandLayout(width: 1200, height: 766, progress: 1)
    #expect(layout.card(1, cursor: 0).titleWhite == 0)
    #expect(layout.card(1, cursor: 1).titleWhite == 1)
    var shade = 0.0
    for sample in 1...500 {
        let pose = layout.card(1, cursor: Double(sample) / 500)
        #expect((0...0.04).contains(pose.titleWhite - shade))
        shade = pose.titleWhite
    }
    let start = WirePulse(elapsed: 0)
    let end = WirePulse(elapsed: WirePulse.period)
    #expect(start.opacity == 0 && end.opacity == 0)
    #expect(WirePulse(elapsed: 0.9).opacity == 1)
    var last = 0.0
    for sample in 0...180 {
        let pulse = WirePulse(elapsed: Double(sample) / 60)
        #expect(abs(pulse.opacity - last) < 0.18)
        #expect((0...1).contains(pulse.position))
        last = pulse.opacity
    }
}

@Test func oppositeKeyCancelsOneStepEvenBeforeTheCenterChanges() {
    for start in [-1, 0, 5, 115] {
        for direction in [-1, 1] {
            let move = HandTravel(from: Double(start), to: start + direction, at: 42)
            for fraction in [0.0, 0.1, 0.4, 0.6, 0.95, 1.0] {
                let now = move.start + move.duration * fraction
                #expect(move.next(-direction, at: now) == start)
            }
        }
    }
}

@Test func rapidIndividualTapsAreCountedWhileHoldingAnArrowStaysBounded() {
    for interval in [0.03, 0.06, 0.15, 0.25] {
        var track = HandTravel(from: 0, to: 1, at: 0)
        for n in 1..<16 {
            let t = interval * Double(n)
            let direction = n < 8 ? 1 : -1
            let target = track.next(direction, at: t, repeating: false)
            #expect(target == (n < 8 ? n + 1 : 15 - n))
            track = track.redirected(to: target, at: t)
        }
        #expect(track.target == 0)
    }
}

@Test func passingCardsStaySeatedAtTheConnector() {
    for width: Double in [900, 1020, 1200] {
        let layout = HandLayout(width: width, height: 610, progress: 1)
        for sample in -100...100 {
            let card = layout.card(0, cursor: Double(sample) / 200)
            let angle = card.degrees * .pi / 180
            // Project the lower edge onto the vertical centerline through
            // the dock. The narrow clearance at the handoff is intentional.
            let edge = card.y + layout.cardHeight * 0.5 * card.scale / cos(angle) - card.x * tan(angle)
            #expect(abs(edge - layout.cardHeight * 0.5) < 5)
        }
    }
}
