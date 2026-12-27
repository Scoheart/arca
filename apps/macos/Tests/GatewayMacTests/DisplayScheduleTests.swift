import Foundation
import SwiftUI
import Testing
@testable import GatewayMac

@MainActor @Test func movingSurfacesFollowTheSystemAnimationSchedule() {
    let origin = Date(timeIntervalSinceReferenceDate: 0)
    for mode in [TimelineScheduleMode.normal, .lowFrequency] {
        let native = AnimationTimelineSchedule().entries(from: origin, mode: mode).prefix(16)
        let active = WorkspaceMotion.frames(active: true).entries(from: origin, mode: mode).prefix(16)
        #expect(Array(active) == Array(native))
        let paused = WorkspaceMotion.frames(active: false).entries(from: origin, mode: mode)
        #expect(Array(paused.prefix(1)).isEmpty)
    }
}
