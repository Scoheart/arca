import GatewayCore
import SwiftUI

@MainActor final class LibraryArt {
    let cache = MarkCache(folder: "providers")
    private let aliases: [String: String]

    init() {
        let file = WorkspaceReader.local().resources.appending(path: "providers/aliases.json")
        aliases = (try? JSONDecoder().decode([String: String].self, from: Data(contentsOf: file))) ?? [:]
    }

    func identity(_ asset: Asset) -> (String, Mark) {
        if let model = asset.modelInfo {
            for id in [model.vendor, model.channel] where !id.isEmpty {
                let key = id.lowercased()
                let name = aliases[key] ?? key
                let mark = cache.mark(name)
                if mark.icon != nil { return (name, mark) }
            }
        }
        return ("", Mark())
    }
}

private let serverSymbols: [String: String] = [
    "documentation": "book", "git": "arrow.triangle.branch", "database": "cylinder",
    "design": "paintpalette", "browser": "macwindow", "cloud": "cloud",
    "search": "magnifyingglass", "security": "lock.shield", "email": "envelope",
    "observability": "waveform.path.ecg", "web": "globe", "automation": "gearshape.2",
    "analytics": "chart.bar", "development": "chevron.left.forwardslash.chevron.right",
    "productivity": "checklist", "ai": "sparkles", "data": "chart.xyaxis.line"
]

struct LibrarySymbol: View {
    let asset: Asset
    let size: CGFloat
    var body: some View {
        if let tags = asset.catalogInfo?.tags,
           let symbol = tags.compactMap({ serverSymbols[$0] }).first {
            Image(systemName: symbol).resizable().scaledToFit()
                .frame(width: size, height: size)
        } else {
            ResourceMark(kind: asset.category, size: size)
        }
    }
}

struct AssetIcon: View {
    let asset: Asset
    let mark: Mark
    let size: CGFloat
    var body: some View {
        let shape = RoundedRectangle(cornerRadius: size * 0.26, style: .continuous)
        ZStack {
            shape.fill(.white).shadow(color: .black.opacity(0.045), radius: 3, y: 1)
            if let icon = mark.icon {
                Image(nsImage: icon).resizable().interpolation(.high).scaledToFit().padding(size * 0.16)
            } else {
                LibrarySymbol(asset: asset, size: size * 0.51).foregroundStyle(asset.category.ink)
            }
        }
        .frame(width: size, height: size)
        .overlay(shape.strokeBorder(.black.opacity(0.085), lineWidth: 0.75))
        .accessibilityHidden(true)
    }
}

struct LibraryItem: View {
    let store: LibraryStore
    let asset: Asset
    let grid, selected: Bool
    let choose: () -> Void
    @State private var hover = false
    var motion = WorkspaceMotion()

    private var contentSwap: AnyTransition {
        if !grid { return .identity }
        if motion.reduced { return .opacity }
        return .asymmetric(
            insertion: .opacity.combined(with: .offset(y: 4)).animation(.easeOut(duration: 0.19).delay(0.045)),
            removal: .opacity.animation(.easeInOut(duration: 0.13))
        )
    }

    private var subtitle: String {
        if let model = asset.modelInfo {
            return model.providerName.isEmpty ? model.api : model.providerName
        }
        if asset.category == .mcp {
            let transport = asset.key.components(separatedBy: "::").last ?? ""
            let purpose = asset.catalogInfo?.tags.first { $0 != "official" && $0 != "community" }
            let source = purpose?.capitalized ?? (asset.detail == "External" ? "External" : "")
            if ["stdio", "http"].contains(transport) {
                return [transport.uppercased(), source].filter { !$0.isEmpty }.joined(separator: " · ")
            }
        }
        if asset.detail.isEmpty {
            return asset.key == asset.title ? asset.category.title : asset.key
        }
        return asset.detail
    }

    var body: some View {
        let agents = store.ordered.filter { asset.connections[$0.id] != nil }
        let shape = RoundedRectangle(cornerRadius: grid ? 15 : 12, style: .continuous)
        Button(action: choose) {
            let layout = grid ? AnyLayout(VStackLayout(alignment: .leading, spacing: 11)) :
                                AnyLayout(HStackLayout(spacing: 13))
            layout {
                AssetIcon(asset: asset, mark: store.assetArt.identity(asset).1, size: grid ? 39 : 36)
                VStack(alignment: .leading, spacing: 3) {
                    Text(asset.title).font(.system(size: 14, weight: .semibold)).tracking(-0.18)
                    Text(subtitle).foregroundStyle(.secondary).font(.system(size: 12))
                }
                .lineLimit(1)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.trailing, grid ? 0 : CGFloat(min(3, agents.count)) * 22 + (agents.count > 3 ? 40 : 10))
            }
            .id(asset.id).transition(contentSwap)
            .padding(.horizontal, grid ? 15 : 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .frame(height: grid ? 119 : 54)
            .background {
                let tint = selected ? asset.category.ink.opacity(0.11) : Color.primary.opacity(hover ? 0.04 : 0)
                if grid {
                    Color.clear.liquidSurface(15, interactive: true, tint: tint)
                } else {
                    shape.fill(tint)
                }
            }
            .overlay(shape.strokeBorder(selected ? asset.category.ink.opacity(0.62) : .black.opacity(grid ? 0.075 : 0),
                                        lineWidth: selected ? 1.5 : 0.8))
            .contentShape(.interaction, shape)
        }
        .buttonStyle(PressFeedback(scale: 0.988)).accessibilityAddTraits(selected ? .isSelected : [])
        .animation(motion.feedback, value: hover)
        .animation(motion.panel, value: selected)
        .overlay(alignment: grid ? .topTrailing : .trailing) {
            HStack(spacing: -4) {
                ForEach(agents.prefix(3)) { agent in
                    Button { store.open(agent.id, asset.category) } label: {
                        AgentGlyph(agent: agent, cache: store.marks, size: 25)
                            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.black.opacity(0.09), lineWidth: 0.6))
                    }.buttonStyle(PressFeedback(scale: 0.91))
                        .accessibilityLabel("Open " + agent.name)
                        .help(agent.name + " · " + asset.linkStatus(for: agent.id))
                }
                if agents.count > 3 {
                    Text("+\(agents.count - 3)").font(.caption).monospacedDigit()
                        .foregroundStyle(.secondary).padding(.leading, 11).allowsHitTesting(false)
                        .contentTransition(motion.number).animation(motion.feedback, value: agents.count)
                }
            }
            .id(asset.id).transition(contentSwap)
            .padding(.trailing, 14).padding(.top, grid ? 18 : 0)
        }
        .onHover { hover = $0 }
    }
}
