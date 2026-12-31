import GatewayCore
import SwiftUI

struct AgentResourceLinks: View {
    let resources: AgentResources
    let section: String

    private struct Item: Identifiable {
        var title: String
        let icon: String
        let url: URL
        var id: String { url.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")) }
    }

    private var items: [Item] {
        let access = resources.access
        if access.kind == .directory {
            return [Item(title: "Catalog listing", icon: "list.bullet", url: access.url)]
        }
        let action: (String, String) = switch access.kind {
        case .download: ("Download", "arrow.down.circle")
        case .install: ("Install guide", "wrench")
        case .web: ("Open web app", "safari")
        case .readme: ("README", "doc.text")
        case .product, .directory: ("Product", "arrow.up.right")
        }
        var result: [Item] = []
        func add(_ title: String, _ icon: String, _ url: URL) {
            let item = Item(title: title, icon: icon, url: url)
            if let index = result.firstIndex(where: { $0.id == item.id }) {
                if title != "Product" && title != "Overview" {
                    result[index].title += " & " + title
                }
            } else {
                result.append(item)
            }
        }
        if resources.website != resources.github { add("Website", "globe", resources.website) }
        add(action.0, action.1, access.url)
        if resources.docs != resources.github {
            add(resources.docs.host() == "glama.ai" ? "Overview" : "Docs", "book", resources.docs)
        }
        if let repo = resources.github { add("GitHub", "chevron.left.forwardslash.chevron.right", repo) }
        return result
    }

    var body: some View {
        ViewThatFits(in: .horizontal) {
            row.labelStyle(.titleAndIcon).fixedSize(horizontal: true, vertical: false)
            row.labelStyle(.titleOnly)
        }
        .font(.system(size: 12, weight: .medium))
        .foregroundStyle(.secondary)
    }

    private var row: some View {
        HStack(spacing: 18) {
            ForEach(items) { item in
                ResourceLink(title: item.title, icon: item.icon, url: item.url)
            }
            if resources.github == nil {
                Label("GitHub unavailable", systemImage: "chevron.left.forwardslash.chevron.right")
                    .foregroundStyle(.tertiary)
                    .help("No verified public GitHub repository for this agent.")
            }
            if let guide = resources.guide(for: section), !items.contains(where: { $0.url == guide }) {
                let name = ["mcp": "MCP", "startup": "Startup Agents"][section] ?? section.capitalized
                ResourceLink(title: name + " guide", icon: "book.pages", url: guide)
            }
        }
    }
}

private struct ResourceLink: View {
    let title: String
    let icon: String
    let url: URL
    @State private var hovered = false

    var body: some View {
        Link(destination: url) {
            Label(title, systemImage: icon)
                .underline(hovered)
                .foregroundStyle(hovered ? Color.accentColor : Color.secondary)
                .padding(.vertical, 3)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .help(url.absoluteString)
    }
}
