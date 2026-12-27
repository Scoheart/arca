import GatewayCore
import SwiftUI

/// Templates are centered on the button. Only their transform and opacity
/// change as the front and its echo move outward.
struct RippleArtwork: Sendable {
    let strokes: Path
    var glints = Path()
    var contact: CGFloat = DockNode.fullRadius

    static func artwork(for kind: AssetCategory) -> Self {
        switch kind {
        case .models: cube
        case .mcp: signal
        case .skills: sparks
        case .subagents: pair
        case .hooks: branches
        case .startup: sunrise
        }
    }

    func scale(radius: CGFloat, distance: CGFloat) -> CGFloat {
        // Paths below use a 36-point design radius, independent of travel.
        let templateRadius: CGFloat = 36
        let extent = DockNode.fullRadius + WirePulse.rippleSpread
        let reach = contact + (extent - contact) * distance / WirePulse.rippleSpread
        return (radius / DockNode.fullRadius) * (reach / templateRadius)
    }

    // The six edges follow the silhouette of the isometric cube.
    private static let cube = Self(strokes: Path { path in
        let corners = (0..<6).map { i in
            let a = CGFloat(i) * .pi / 3
            return CGPoint(x: 36 * sin(a), y: -36 * cos(a))
        }
        func inset(_ a: CGPoint, toward b: CGPoint) -> CGPoint {
            CGPoint(x: a.x + (b.x - a.x) * 0.11, y: a.y + (b.y - a.y) * 0.11)
        }
        path.move(to: inset(corners[0], toward: corners[1]))
        for i in 1...6 {
            let corner = corners[i % 6]
            path.addLine(to: inset(corner, toward: corners[i - 1]))
            path.addQuadCurve(to: inset(corner, toward: corners[(i + 1) % 6]), control: corner)
        }
        path.closeSubpath()
    }, contact: 28)

    // The two sides leave the connector and the caption unobstructed.
    private static let signal = Self(strokes: Path { path in
        for side: CGFloat in [-1, 1] {
            path.move(to: CGPoint(x: side * 25, y: -25))
            path.addCurve(to: CGPoint(x: side * 25, y: 25),
                          control1: CGPoint(x: side * 40, y: -12),
                          control2: CGPoint(x: side * 40, y: 12))
        }
    }, contact: 25)

    private static let sparks = Self(strokes: Path { path in
        path.move(to: CGPoint(x: -26, y: -17))
        path.addLine(to: CGPoint(x: -32, y: -21))
        path.move(to: CGPoint(x: 30, y: 9))
        path.addLine(to: CGPoint(x: 37, y: 11))
        path.move(to: CGPoint(x: 15, y: 26))
        path.addLine(to: CGPoint(x: 18, y: 31))
    }, glints: Path { path in
        for (x, y, r): (CGFloat, CGFloat, CGFloat) in [(30, -20, 8), (-33, 10, 6), (-12, -31, 4)] {
            let c = CGPoint(x: x, y: y)
            path.move(to: CGPoint(x: x, y: y - r))
            path.addQuadCurve(to: CGPoint(x: x + r, y: y), control: c)
            path.addQuadCurve(to: CGPoint(x: x, y: y + r), control: c)
            path.addQuadCurve(to: CGPoint(x: x - r, y: y), control: c)
            path.addQuadCurve(to: CGPoint(x: x, y: y - r), control: c)
            path.closeSubpath()
        }
    }, contact: 27)

    private static let pair = Self(strokes: Path { path in
        for side: CGFloat in [-1, 1] {
            path.addEllipse(in: CGRect(x: side * 11 - 26, y: -29, width: 52, height: 58))
        }
    }, contact: 28)

    private static let branches = Self(strokes: Path { path in
        for side: CGFloat in [-1, 1] {
            path.move(to: CGPoint(x: side * 27, y: 0))
            path.addLine(to: CGPoint(x: side * 33, y: 0))
            for tip: CGFloat in [-1, 1] {
                path.move(to: CGPoint(x: side * 33, y: 0))
                path.addCurve(to: CGPoint(x: side * 41, y: tip * 15),
                              control1: CGPoint(x: side * 39, y: 0),
                              control2: CGPoint(x: side * 35, y: tip * 15))
            }
        }
    }, glints: Path { path in
        for x: CGFloat in [-41, 41] {
            for y: CGFloat in [-15, 15] {
                path.addEllipse(in: CGRect(x: x - 2.4, y: y - 2.4, width: 4.8, height: 4.8))
            }
        }
    })

    private static let sunrise = Self(strokes: Path { path in
        path.addArc(center: .zero, radius: 32, startAngle: .degrees(-48),
                    endAngle: .degrees(228), clockwise: false)
        for degrees: CGFloat in [-25, 0, 25] {
            let a = degrees * .pi / 180
            path.move(to: CGPoint(x: 29 * sin(a), y: -29 * cos(a)))
            path.addLine(to: CGPoint(x: 36 * sin(a), y: -36 * cos(a)))
        }
    }, contact: 27)
}
