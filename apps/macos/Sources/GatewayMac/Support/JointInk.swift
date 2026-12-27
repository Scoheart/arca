import AppKit
import GatewayCore
import SwiftUI

/// Cache a dark enough version of each card's pigment once, then mix only
/// the two visible pigments. Interpolation in sRGB preserves the contrast bound.
struct JointInk: Equatable {
    let red, green, blue: Double
    var color: Color { Color(.sRGB, red: red, green: green, blue: blue) }

    init(tint: NSColor) {
        let color = tint.usingColorSpace(.sRGB) ?? NSColor(srgbRed: 0.25, green: 0.26, blue: 0.28, alpha: 1)
        let r = color.redComponent, g = color.greenComponent, b = color.blueComponent
        func linear(_ c: Double) -> Double {
            c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4)
        }
        func luminance(_ k: Double) -> Double {
            0.2126 * linear(r*k) + 0.7152 * linear(g*k) + 0.0722 * linear(b*k)
        }
        var k = 0.82
        if luminance(k) > 0.17 {
            var low = 0.0, high = k
            for _ in 0..<10 {
                let mid = (low + high) / 2
                if luminance(mid) > 0.17 { high = mid } else { low = mid }
            }
            k = low
        }
        self.init(red: r*k, green: g*k, blue: b*k)
    }

    private init(red: Double, green: Double, blue: Double) {
        self.red = red
        self.green = green
        self.blue = blue
    }

    func blended(toward other: Self, amount: Double) -> Self {
        guard amount > 0 else { return self }
        guard amount < 1 else { return other }
        return Self(red: red + amount * (other.red - red),
                    green: green + amount * (other.green - green),
                    blue: blue + amount * (other.blue - blue))
    }

    static func at(cursor: Double, count: Int, pigment: (Int) -> Self) -> Self {
        let left = Int(floor(cursor))
        let amount = HandLayout.focus(distance: Double(left + 1) - cursor)
        let a = pigment(HandTravel.wrapped(left, count: count))
        guard amount > 0 else { return a }
        return a.blended(toward: pigment(HandTravel.wrapped(left + 1, count: count)), amount: amount)
    }
}
