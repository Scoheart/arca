import SwiftUI

struct WorkspaceToolbar: ToolbarContent {
    let store: LibraryStore
    var motion = WorkspaceMotion()

    var body: some ToolbarContent {
        ToolbarItem(placement: .navigation) {
            HStack(spacing: 9) {
                ZStack {
                    if store.route == .detail {
                        let destination = "Back to \(store.detailOrigin.title)"
                        Button(destination, systemImage: "chevron.left") { store.route = store.detailOrigin }
                            .labelStyle(.iconOnly)
                            .buttonStyle(GlassButtonStyle(width: 31, height: 31))
                            .help(destination)
                            .transition(motion.reveal(x: 5))
                    } else {
                        HandMark().frame(width: 30, height: 28).accessibilityHidden(true)
                            .transition(motion.reveal(x: -5))
                    }
                }
                .frame(width: 31, height: 31)
                .animation(motion.panel, value: store.route == .detail)
                Text("Agent Gateway")
                    .font(.system(size: 17, weight: .semibold))
                    .tracking(-0.55)
                    .foregroundStyle(Color(white: 0.09))
            }
            .padding(.leading, 4)
            .fixedSize()
        }
        .sharedBackgroundVisibility(.hidden)

        ToolbarItem(placement: .principal) {
            SectionSwitch(store: store)
        }
        .sharedBackgroundVisibility(.hidden)

        ToolbarItem(placement: .primaryAction) {
            WorkspaceActions(store: store)
        }
        .sharedBackgroundVisibility(.hidden)
    }
}

private struct HandMark: View {
    var body: some View {
        ZStack {
            ForEach(-1...1, id: \.self) { index in
                RoundedRectangle(cornerRadius: 3.5, style: .continuous)
                    .fill(Color(white: 0.42 - Double(index) * 0.34))
                    .overlay(RoundedRectangle(cornerRadius: 3.5, style: .continuous)
                        .strokeBorder(.white.opacity(0.44), lineWidth: 0.65))
                    .frame(width: 13.5, height: 18)
                    .rotationEffect(.degrees(Double(index) * 13))
                    .offset(x: CGFloat(index) * 5.5, y: CGFloat(-index) * 1.4)
            }
        }
    }
}

extension GlassTabLayout where Item == Route {
    static var workspace: Self {
        Self(items: [.agents, .library, .remote], tabWidth: 104, tabHeight: 28, padding: 4)
    }
}

private struct SectionSwitch: View {
    let store: LibraryStore

    var body: some View {
        let current = store.route == .detail ? store.detailOrigin : store.route
        GlassTabStrip(
            layout: .workspace, selection: current,
            select: { store.route = $0 },
            accessibilityTitle: { $0.title },
            hint: { $0.title + ($0 == .agents ? "  ⌘1" : $0 == .library ? "  ⌘2" : "  ⌘3") }
        ) { route, active in
            Text(route.title)
                .font(.system(size: 13, weight: active ? .semibold : .medium))
                .lineLimit(1)
        }
        .fixedSize()
        .accessibilityLabel("Workspace")
    }
}

private struct WorkspaceActions: View {
    let store: LibraryStore
    var motion = WorkspaceMotion()

    var body: some View {
        HStack(spacing: 5) {
            if store.route != .agents || store.ordered.isEmpty {
                Button { store.finding = true } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "magnifyingglass")
                            .font(.system(size: 14, weight: .medium))
                        Text("⌘K")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(.secondary)
                    }
                    .padding(.horizontal, 1)
                }
                .buttonStyle(GlassButtonStyle(height: 31))
                .help("Search Agents  ⌘K")
                .accessibilityLabel("Search Agents")
                .padding(.trailing, 6)
            }

            HStack(spacing: 0) {
                Button {
                    Task {
                        if store.route == .remote { await store.remote.refresh() }
                        else { await store.refresh() }
                    }
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .symbolEffect(.rotate, options: .repeating, isActive: (store.route == .remote ? store.remote.loading : store.busy) && !motion.reduced)
                }
                .buttonStyle(GlassGroupedIconButtonStyle())
                .accessibilityLabel("Refresh \(store.route == .remote ? Route.remote.title : Route.library.title)")
                .help("Refresh \(store.route == .remote ? Route.remote.title : Route.library.title)  ⌘R")
                .disabled(store.route == .remote ? store.remote.loading || store.remote.operating : store.busy)

                SettingsLink { Image(systemName: "slider.horizontal.3") }
                    .buttonStyle(GlassGroupedIconButtonStyle())
                    .accessibilityLabel("Settings")
                    .help("Settings  ⌘,")
            }
            .padding(.horizontal, 2)
            .glassEffect(.regular, in: .capsule)
        }
        .foregroundStyle(Color(white: 0.11))
        .padding(.trailing, 4)
        .fixedSize()
    }
}
