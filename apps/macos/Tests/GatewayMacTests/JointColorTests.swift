import AppKit
import GatewayCore
import Testing
@testable import GatewayMac

@Test func jointColorKeepsTheHueAndWhiteChevronLegible() {
    let blue = JointInk(tint: .init(srgbRed: 0.13, green: 0.52, blue: 1, alpha: 1))
    let gold = JointInk(tint: .init(srgbRed: 1, green: 0.88, blue: 0.15, alpha: 1))
    let neutral = JointInk(tint: .white)
    #expect(blue.blue > blue.green && blue.green > blue.red)
    #expect(gold.red > gold.green && gold.green > gold.blue)
    #expect(abs(neutral.red - neutral.blue) < 0.01)
    for a in [blue, gold, neutral] {
        for i in 0...40 {
            let color = a.blended(toward: gold, amount: Double(i) / 40)
            func linear(_ c: Double) -> Double { c <= 0.04045 ? c/12.92 : pow((c+0.055)/1.055, 2.4) }
            let l = 0.2126*linear(color.red) + 0.7152*linear(color.green) + 0.0722*linear(color.blue)
            #expect(1.05 / (l + 0.05) >= 4.5)
        }
    }
}

@Test func jointColorTracksTheVisibleCardsThroughWrapAndReversal() {
    let layout = HandLayout(width: 1200, height: 760, progress: 1)
    let palette = [NSColor.systemBlue, .systemRed, .systemGreen].map { JointInk(tint: $0) }
    func ink(_ cursor: Double) -> JointInk {
        JointInk.at(cursor: cursor, count: palette.count) { palette[$0] }
    }
    #expect(ink(-1) == palette[2])
    #expect(ink(3) == palette[0])
    for i in 0...100 {
        let cursor = -1 + Double(i)/100
        let focus = layout.card(0, cursor: cursor).focus
        #expect(ink(cursor) == palette[2].blended(toward: palette[0], amount: focus))
    }
    let motion = HandTravel(from: 0, to: 1, at: 0)
    let reversed = motion.redirected(to: 0, at: 0.2)
    #expect(ink(motion.cursor(at: 0.2)) == ink(reversed.cursor(at: 0.2)))
}
