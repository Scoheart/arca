import SwiftUI

@main
@MainActor
struct ArcaIOSApp: App {
    @State private var workspace = Workspace()
    @State private var history = RequestHistory()

    var body: some Scene {
        WindowGroup {
            PlaygroundView(workspace: workspace, history: history)
                .tint(ArcaTheme.accentText)
        }
    }
}
