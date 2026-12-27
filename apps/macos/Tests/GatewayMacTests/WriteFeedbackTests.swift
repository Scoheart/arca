import GatewayCore
import Testing
@testable import GatewayMac

@Test func unsupportedNativeProjectionIsReportedAsNotApplied() {
    let outcome = WriteOutcome(.unsupported, target: "models:office", detail: "No native projection adapter is available.")
    #expect(gatewayWriteMessage("Assign model", outcome) == "Not applied: No native projection adapter is available.")
}

@Test func appliedAndNoOpWritesHaveDistinctFeedback() {
    #expect(gatewayWriteMessage("Update library item", WriteOutcome(.applied, target: "registry.json")) == "Update library item saved.")
    #expect(gatewayWriteMessage("Update library item", WriteOutcome(.noOp, target: "registry.json")) == "No change: Update library item was already set.")
}

@Test func pendingAssignmentIsNotReportedAsApplied() {
    let outcome = WriteOutcome(.pending, target: "settings.json", detail: "No native target has confirmed projection.")
    #expect(gatewayWriteMessage("Assign library item", outcome) == "Pending: No native target has confirmed projection.")
}
