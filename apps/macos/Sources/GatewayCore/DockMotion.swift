import CoreGraphics
import Foundation

public struct DockNode: Identifiable, Equatable, Sendable {
    public let kind: AssetCategory
    public var id: AssetCategory { kind }
    public var center: CGPoint
    public var slotWidth, compactLabel, visibility, labelOpacity: Double
    public var summary: String
    public var count: Int
    public var summaryOpacity: Double = 1
    // The material, glyph and wire must retire at the same point. A nonzero
    // minimum radius leaves a glass bubble even after its content has faded.
    public static let fullRadius = 24.0
    public var radius: Double { Self.fullRadius * visibility * (2 - visibility) }
    public var wireEnd: CGPoint { CGPoint(x: center.x, y: center.y - radius) }
}

public struct DockFrame: Equatable, Sendable {
    public var expansion: Double
    public var nodes: [DockNode]
    // Follow the returning symbols, including a reversal during a reflow.
    // Retiring branches have proportionally less influence on the center.
    public var barCenterY: Double {
        var weightedY = 0.0, weight = 0.0
        for node in nodes {
            weightedY += node.center.y * node.visibility
            weight += node.visibility
        }
        return weight > 0 ? weightedY / weight : 2
    }
    public subscript(_ kind: AssetCategory) -> DockNode? { nodes.first { $0.kind == kind } }

    public init(layout: HandLayout, categories: [AssetCategory], summaries: [AssetCategory: String],
                counts: [AssetCategory: Int]) {
        expansion = layout.progress
        let n = categories.count
        nodes = categories.enumerated().map { index, kind in
            DockNode(kind: kind, center: layout.node(index, count: n), slotWidth: layout.barWidth / Double(n),
                     compactLabel: n == 3 ? 1 - layout.progress : 0, visibility: 1, labelOpacity: layout.progress,
                     summary: summaries[kind] ?? "", count: counts[kind] ?? 0)
        }
    }

    /// Sample both the connector and its button from the same presentation
    /// state. A reversal can use this frame as its next starting point.
    public func toward(_ target: Self, progress t: Double) -> Self {
        guard t > 0 else { return self }
        guard t < 1 else { return target }
        let f = ease(t)
        var frame = self
        frame.expansion = mix(expansion, target.expansion, f)
        let compactBar = expansion == 0 && target.expansion == 0
        // A partly retired item's slot may already be occupied on reversal.
        let reflow = compactBar && (nodes.map(\.kind) != target.nodes.map(\.kind) ||
                                   nodes.contains { $0.visibility < 1 })
        frame.nodes = AssetCategory.allCases.compactMap { kind -> DockNode? in
            let old = self[kind]
            let new = target[kind]
            guard let reference = new ?? old else { return nil }
            var hidden = reference
            hidden.center = compactBar
                ? CGPoint(x: reference.center.x, y: 6)
                : CGPoint(x: reference.center.x * 0.08, y: 24)
            hidden.visibility = 0
            hidden.compactLabel = 0
            hidden.labelOpacity = 0
            let a = old ?? hidden
            let b = new ?? hidden
            // Retire obsolete branches first; new branches follow so two
            // different capabilities never exchange their text in place.
            let entering = new != nil && a.visibility < 1
            let leaving = new == nil
            let shared = reflow ? ease((t - 0.22) / 0.56) : f
            let p = entering ? ease((t - 0.16) / 0.84) : leaving ? ease(t / 0.84) : shared
            var node = a
            let start = HandLayout.spread(expansion)
            let span = HandLayout.spread(target.expansion) - start
            let horizontal = abs(span) < 0.00001 ? p :
                (HandLayout.spread(mix(expansion, target.expansion, p)) - start) / span
            let vertical = entering || leaving ? p - 0.64 * p * (1 - p) * (entering ? 1 : -1) : p
            node.center = CGPoint(x: mix(a.center.x, b.center.x, horizontal),
                                  y: mix(a.center.y, b.center.y, vertical))
            node.slotWidth = mix(a.slotWidth, b.slotWidth, shared)
            // Give shared symbols room before another symbol enters a gap.
            let window = compactBar ? 0.51 : 0.56
            let visibility = entering ? ease((t + window - 1) / window) : leaving ? ease(t / window) : f
            node.visibility = mix(a.visibility, b.visibility, visibility)
            guard node.visibility > 0 else { return nil }
            let label = b.labelOpacity > a.labelOpacity ? ease((t - 0.53) / 0.45) : ease(t / 0.38)
            node.labelOpacity = mix(a.labelOpacity, b.labelOpacity, label)
            let compact = b.compactLabel > a.compactLabel ? ease((t - 0.58) / 0.42) : ease(t / 0.33)
            node.compactLabel = mix(a.compactLabel, b.compactLabel, compact)
            if a.summary != b.summary || a.count != b.count {
                if t < 0.5 {
                    node.summaryOpacity = a.summaryOpacity * (1 - ease(t * 2))
                } else {
                    node.summary = b.summary
                    node.count = b.count
                    node.summaryOpacity = ease((t - 0.5) * 2)
                }
            } else {
                node.summaryOpacity = mix(a.summaryOpacity, b.summaryOpacity, f)
            }
            return node
        }
        return frame
    }
}

/// Travel, contact and the outgoing ring share one clock, including when
/// a hand movement takes over sampling from the resting wire canvas.
public struct WirePulse: Sendable {
    public static let period = 3.6
    public static let rippleSpread = 20.0
    public let position, opacity: Double
    private let contactAge: Double

    public struct Ripple: Sendable {
        public let progress, distance, opacity: Double
    }

    public init(elapsed: Double) {
        let phase = max(0, elapsed).truncatingRemainder(dividingBy: Self.period)
        let arrival = 1.96
        let t = phase / arrival
        position = min(1, 0.55 * t + 0.45 * ease(t))
        contactAge = phase - arrival
        opacity = ease(t / 0.11) * (1 - ease(contactAge / 0.16))
    }

    /// All branches reach the glass together. Only their response differs.
    public func ripples(for kind: AssetCategory) -> (primary: Ripple, echo: Ripple?) {
        switch kind {
        case .models:
            (ring(duration: 1.40), nil)
        case .mcp:
            (ring(duration: 1.26), ring(duration: 1.12, delay: 0.145, spread: 14, intensity: 0.5))
        case .skills:
            (ring(duration: 1.16, spread: 18, intensity: 0.95), nil)
        case .subagents:
            (ring(duration: 1.33), ring(duration: 1.08, delay: 0.18, spread: 12, intensity: 0.34))
        case .hooks:
            (ring(duration: 1.04, spread: 12, intensity: 0.92), nil)
        case .startup:
            (ring(duration: 1.32), nil)
        }
    }

    private func ring(duration: Double, delay: Double = 0, spread: Double = rippleSpread,
                      intensity: Double = 1) -> Ripple {
        let age = contactAge - delay
        let t = min(1, max(0, age / duration))
        let progress = t * (2 - t)
        // Keep contact crisp even on the longest wave. Let the shape emerge
        // from under the glass before easing the light down to zero.
        let envelope = ease(age / 0.08) * (1 - ease((t - 0.12) / 0.88))
        return Ripple(progress: progress, distance: spread * progress, opacity: intensity * envelope)
    }
}

private func mix(_ a: Double, _ b: Double, _ t: Double) -> Double { a + (b - a) * t }

private func ease(_ t: Double) -> Double {
    let x = max(0, min(1, t))
    return x * x * (3 - 2 * x)
}
