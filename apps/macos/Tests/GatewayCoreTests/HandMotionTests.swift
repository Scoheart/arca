import Foundation
import Testing
@testable import GatewayCore

@Test func expandedDockLeavesTheExposedCardFacesClickable() {
    for width: Double in [900, 1200] {
        let layout = HandLayout(width: width, height: width == 900 ? 546 : 766, progress: 1)
        let bounds = layout.dockBounds
        for sign: Double in [-1, 1] {
            for inset: Double in [8, 20, 85] {
                let x = sign * (layout.cardWidth / 2 + inset)
                #expect(!bounds.contains(CGPoint(x: x, y: -layout.cardHeight / 2 - 14)))
            }
        }
        #expect(bounds.contains(CGPoint(x: 0, y: -21)))
        #expect(bounds.contains(CGPoint(x: 0, y: layout.drop + 98)))
    }
}

@Test func sideClickDoesNotPromoteTheDestinationBeforeTheMove() {
    let layout = HandLayout(width: 1200, height: 766, progress: 1)
    for step in [-2, -1, 1, 2] {
        let track = HandTravel(from: 0, to: step, at: 10)
        let initial = track.cursor(at: 10)
        let old = layout.card(0, cursor: initial)
        let incoming = layout.card(step, cursor: initial)
        #expect(old.depth > incoming.depth)
        #expect(old.focus == 1 && incoming.focus == 0)
        #expect(old.x == 0)
        #expect(track.cursor(at: 12) == Double(step))
        #expect(layout.card(step, cursor: track.cursor(at: 12)).focus == 1)
    }
}

@Test func depthChangesOnlyWhenBothFacesCanPass() {
    for width: Double in [900, 1200, 1600] {
        let layout = HandLayout(width: width, height: 724, progress: 0)
        let left = layout.card(0, cursor: 0.5)
        let right = layout.card(1, cursor: 0.5)
        let radians = abs(left.degrees) * .pi / 180
        let projected = (layout.cardWidth * cos(radians) + layout.cardHeight * sin(radians)) * left.scale
        #expect(right.x - left.x >= projected)
        #expect(right.x - left.x - projected < 16)
        #expect(left.focus == right.focus && left.focus > 0 && left.focus < 1)
        #expect(layout.card(0,cursor:0.4).depth > layout.card(1,cursor:0.4).depth)
        #expect(layout.card(0,cursor:0.6).depth < layout.card(1,cursor:0.6).depth)
    }
}

@Test func visibleSlotsStayIdentifiableDuringInterruptionAndWrap() {
    let layout = HandLayout(width: 1200, height: 766, progress: 1)
    let first = HandTravel(from: 115, to: 117, at: 5)
    let cursor = first.cursor(at: 5.14)
    #expect(cursor > 115 && cursor < 117)
    let reverse = HandTravel(from: cursor, to: 114, at: 5.14)
    #expect(reverse.cursor(at: 5.14) == cursor)
    #expect(reverse.cursor(at: 6) == 114)
    #expect(HandTravel.wrapped(-1, count: 116) == 115)
    #expect(HandTravel.wrapped(116, count: 116) == 0)
    for c in stride(from: -2.0, through: 2, by: 0.005) {
        let slot = layout.card(0, cursor:c)
        let next = layout.card(0, cursor:c + 0.005)
        #expect(abs(slot.x - next.x) < 3)
        #expect(abs(slot.focus - next.focus) < 0.02)
        #expect(abs(slot.scale - next.scale) < 0.01)
    }
    #expect(layout.card(3, cursor: 0).opacity == 0)
    #expect(layout.card(3, cursor: 0.5).opacity > 0)
    #expect(layout.card(3, cursor: 1).opacity == 1)
}

@Test func repeatedNavigationNeverQueuesDistantOffscreenCards() {
    let layout = HandLayout(width: 1200, height: 766, progress: 0)
    for step in [-1, 1] {
        var track = HandTravel(from: 0, to: step, at: 0)
        for n in 1...12 {
            let time = Double(n) * 0.06
            let cursor = track.cursor(at: time)
            let next = track.next(step, at: time)
            if next != track.target { track = HandTravel(from: cursor, to: next, at: time) }
            #expect(abs(Double(next) - cursor) <= 1.5)
            let index = Int(cursor.rounded())
            let current = layout.card(index, cursor: cursor)
            let frame = layout.card(index, cursor: track.cursor(at: time + 1.0 / 60))
            #expect(abs(frame.x-current.x) < 45)
        }
        let reversed = track.next(-step, at: 0.73)
        #expect((Double(reversed)-track.cursor(at:0.73))*Double(step) < 0)
    }
}

@Test func titleAndIconAlwaysHaveOneContinuousAnchor() {
    let layout = HandLayout(width: 1200, height: 766, progress: 1)
    #expect(layout.card(0, cursor: 0).alignment == 0)
    #expect(layout.card(1, cursor: 0).alignment == 1)
    #expect(layout.card(-1, cursor: 0).alignment == 0)
    for offset in stride(from: -2.0, through: 2, by: 0.01) {
        let a = layout.card(1, cursor: offset).alignment
        let b = layout.card(1, cursor: offset + 0.01).alignment
        #expect(abs(a-b) < 0.025)
    }
}
