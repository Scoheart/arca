import SwiftUI
import GatewayCore

@main struct GatewayMacApp: App {
    @State private var store = LibraryStore()
    var body: some Scene {
        Window("Agent Gateway", id: "workspace") {
            ContentView(store: store)
                .frame(minWidth: 900, minHeight: 600)
                .tint(.primary)
                .preferredColorScheme(.light)
                .task { await store.refresh() }
        }
        .defaultSize(width: 1200, height: 820)
        .windowToolbarStyle(.unified(showsTitle: false))
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("Find Agent…") { store.finding = true }.keyboardShortcut("k")
                Button("Refresh \(Route.library.title)") { Task { await store.refresh() } }.keyboardShortcut("r")
            }
            CommandMenu("Navigate") {
                Button(Route.agents.title) { store.route = .agents }.keyboardShortcut("1")
                Button(Route.library.title) { store.route = .library }.keyboardShortcut("2")
                Button(Route.remote.title) { store.route = .remote }.keyboardShortcut("3")
                Button(Route.detail.title) { store.open(store.current) }.keyboardShortcut(.return).disabled(store.selection == nil)
            }
        }
        Settings { GatewaySettingsView(store: store) }
    }
}

struct ContentView: View {
    @Bindable var store: LibraryStore
    var motion = WorkspaceMotion()
    var body: some View {
        ZStack {
            Color.white.ignoresSafeArea()
            if store.route == .remote {
                RemoteView(store: store)
                    .transition(motion.reveal(x: 22))
            } else if store.ordered.isEmpty {
                if let message = store.problem {
                    ContentUnavailableView("Cannot open workspace", systemImage: "exclamationmark.triangle", description: Text(message))
                } else if store.busy { ProgressView() }
                else { ContentUnavailableView("No agents", systemImage: "rectangle.stack") }
            } else {
                switch store.route {
                case .agents:
                    AgentHand(store: store)
                        .transition(motion.reveal(x: -22))
                case .library:
                    LibraryView(store: store)
                        .transition(motion.reveal(x: 22))
                case .remote:
                    RemoteView(store: store)
                        .transition(motion.reveal(x: 22))
                case .detail:
                    AgentDetail(store: store)
                        .transition(motion.reveal(y: 17))
                }
            }
        }
        .clipped()
        .animation(motion.page, value: store.route)
        .animation(motion.panel, value: store.ordered.isEmpty)
        .safeAreaInset(edge: .top) {
            if let problem = store.problem, !store.ordered.isEmpty {
                Label(problem + " Showing the previous snapshot.", systemImage: "exclamationmark.triangle").padding(8)
                    .transition(motion.reveal(y: -6))
            }
        }
        .animation(motion.panel, value: store.problem)
        .toolbarBackgroundVisibility(.hidden, for: .windowToolbar)
        .toolbar { WorkspaceToolbar(store: store) }
        .sheet(isPresented: $store.finding) { AgentFinder(store: store) }
        .task(id: store.route == .remote) {
            if store.route == .remote { await store.remote.refresh() }
        }
    }
}
