import AppKit
import SwiftUI

/// Trackpad deltas are in points. Commit once per contact, never from momentum.
struct CardSwipe {
    private var tracking = false
    private var x = 0.0
    private var vertical = 0.0

    mutating func input(x dx: Double, y dy: Double, phase: NSEvent.Phase, momentum: Bool = false) -> Int? {
        if momentum || phase.contains(.cancelled) || phase.contains(.ended) {
            tracking = false
            return nil
        }
        if phase.contains(.began) {
            tracking = true
            x = 0
            vertical = 0
        }
        guard tracking, phase.contains(.began) || phase.contains(.changed) else { return nil }
        x += dx
        vertical += abs(dy)
        if vertical >= 10 && vertical >= abs(x) {
            tracking = false
            return nil
        }
        guard abs(x) >= 44, abs(x) > vertical * 1.6 else { return nil }
        tracking = false
        return x < 0 ? 1 : -1
    }
}

struct CardSwipeRegion: NSViewRepresentable {
    let enabled: Bool
    let step: (Int) -> Void

    func makeNSView(context: Context) -> Region { Region() }
    func updateNSView(_ view: Region, context: Context) {
        view.step = enabled ? step : nil
        if !enabled { view.swipe = CardSwipe() }
    }

    final class Region: NSView {
        var step: ((Int) -> Void)?
        var swipe = CardSwipe()
        private var monitor: Any?

        override func hitTest(_ point: NSPoint) -> NSView? { nil }

        override func viewWillMove(toWindow newWindow: NSWindow?) {
            super.viewWillMove(toWindow: newWindow)
            if let monitor { NSEvent.removeMonitor(monitor); self.monitor = nil }
            swipe = CardSwipe()
            guard newWindow != nil else { return }
            monitor = NSEvent.addLocalMonitorForEvents(matching: .scrollWheel) { [weak self] event in
                guard let self, let window = self.window, event.window === window else { return event }
                guard let step = self.step, window.isKeyWindow, window.attachedSheet == nil,
                      !self.isHiddenOrHasHiddenAncestor, event.hasPreciseScrollingDeltas,
                      event.modifierFlags.intersection([.command, .option, .control, .shift]).isEmpty,
                      self.visibleRect.contains(self.convert(event.locationInWindow, from: nil)) else {
                    self.swipe = CardSwipe()
                    return event
                }
                if let direction = self.swipe.input(x: event.scrollingDeltaX, y: event.scrollingDeltaY,
                                                    phase: event.phase, momentum: !event.momentumPhase.isEmpty) {
                    step(direction)
                    return nil
                }
                return event
            }
        }
    }
}
