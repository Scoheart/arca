import Foundation

/// The cursor is in unwrapped slot coordinates. Only asset lookup wraps,
/// so crossing the first/last agent never reverses the path of a card.
public struct HandTravel: Sendable, Equatable {
    public let origin: Double
    public let target: Int
    public let start, duration: Double

    private let velocity, carryDuration: Double

    public init(from origin: Double, to target: Int, at time: Double, velocity: Double = 0) {
        self.origin = origin
        self.target = target
        self.start = time
        let distance = Double(target) - origin
        duration = min(0.64, 0.22 + 0.17 * abs(distance))
        let reversing = distance * velocity < 0
        carryDuration = reversing ? 0.06 : duration
        // A cubic tangent can carry a moving card through another click.
        // Brake within a few frames if the user changes direction.
        let cap = reversing ? 5.0 : 2.4 * abs(distance) / duration
        self.velocity = min(cap, max(-cap, velocity))
    }

    public func cursor(at time: Double) -> Double {
        let t = min(1, max(0, (time - start) / duration))
        let elapsed = min(carryDuration, max(0, time - start))
        let tail = 1 - elapsed / carryDuration
        return origin + (Double(target) - origin) * smooth(t) + velocity * elapsed * tail * tail
    }

    public func redirected(to destination: Int, at time: Double) -> Self {
        let t = min(1, max(0, (time - start) / duration))
        let u = min(1, max(0, (time - start) / carryDuration))
        let speed = (Double(target) - origin) * 6 * t * (1 - t) / duration
            + velocity * (1 - u) * (1 - 3 * u)
        return Self(from: cursor(at: time), to: destination, at: time, velocity: speed)
    }

    /// A search result already visible in the hand should travel from its
    /// current slot, even across the wrapped ends. Other results replace it.
    public static func nearbySlot(_ selection: Int, from slot: Int, count: Int) -> Int? {
        guard count > 0 else { return nil }
        for delta in [0, 1, -1, 2, -2] where wrapped(slot + delta, count: count) == selection {
            return slot + delta
        }
        return nil
    }

    public func next(_ direction: Int, at time: Double, repeating: Bool = true) -> Int {
        // Count each deliberate tap. Only coalesce OS key repeats so a held
        // arrow cannot build up a queue that keeps moving after key-up.
        guard repeating else { return target + direction }
        let x = cursor(at: time)
        // An opposite key before halfway cancels the pending step. Rounding
        // first would skip the starting card and move an extra slot.
        if (Double(target) - origin) * Double(direction) < 0 {
            return direction > 0 ? max(target + 1, Int(ceil(x))) : min(target - 1, Int(floor(x)))
        }
        return Int(x.rounded()) + direction
    }

    public static func wrapped(_ index: Int, count: Int) -> Int {
        (index % count + count) % count
    }
}

private func smooth(_ x: Double) -> Double {
    let t = min(1, max(0, x))
    return t * t * (3 - 2 * t)
}

public struct HandCard: Sendable {
    public var alignment: Double { x > 0 ? 1 - focus : 0 }
    public var titleWhite: Double { smooth((focus - 0.31) / 0.36) }
    public let x, y, scale, degrees, depth, focus, opacity: Double
}

extension HandLayout {
    public static func focus(distance: Double) -> Double {
        smooth((0.85 - abs(distance)) / 0.70)
    }

    public func card(_ index: Int, cursor: Double) -> HandCard {
        let offset = Double(index) - cursor
        let d = abs(offset)
        let adjacent = min(1, d)
        let far = smooth(d - 1)
        let exit = smooth(d - 2)
        let edge = (span - cardWidth * 0.71) / 2 - 41
        let near = cardWidth * 0.55
        // At half a slot the two rotated faces clear one another by 3–5 pt.
        // Until then the outgoing card stays in front. No destination z-index.
        let spread = 1 - pow(1 - adjacent, 2.6)
        let x = near * spread + (edge - near) * far - cardWidth * 0.05 * exit
        // Scaling and tilting both raise the lower edge. Compensate at the
        // handoff so it pivots over the joint without moving the wires.
        let pivot = cardHeight * 0.078 * pow(sin(.pi * adjacent), 2)
        return HandCard(
            x: offset < 0 ? -x : x, y: 7 * smooth(adjacent) + 3 * far + pivot,
            scale: 1 - 0.235 * smooth(adjacent) - 0.055 * far - 0.045 * exit,
            degrees: 5.8 * min(2, max(-2, offset)), depth: 100 - d * 10,
            focus: Self.focus(distance: d), opacity: 1 - exit
        )
    }
}
