import SwiftUI

struct ProviderIcon: View {
    let id: String
    var size: CGFloat = 32

    var body: some View {
        let logo = Self.logo(id)
        let tile = RoundedRectangle(cornerRadius: size * 0.25)
        Group {
            if let logo {
                Image(uiImage: logo)
                    .resizable()
                    .scaledToFit()
                    .padding(size * 0.14)
            } else {
                Image(systemName: Self.fallbackSymbol(id))
                    .font(.system(size: size * 0.5, weight: .medium))
                    .foregroundStyle(ArcaTheme.accentText)
            }
        }
        .frame(width: size, height: size)
        .background(logo == nil ? ArcaTheme.subtle : .white, in: tile)
        .overlay { tile.strokeBorder(ArcaTheme.hairline, lineWidth: 0.5) }
        .accessibilityHidden(true)
    }

    static func menuImage(_ id: String) -> Image {
        if let logo = logo(id) { return Image(uiImage: logo).renderingMode(.original) }
        return Image(systemName: fallbackSymbol(id))
    }

    private static func fallbackSymbol(_ id: String) -> String {
        id == "custom" ? "slider.horizontal.3" : "server.rack"
    }

    private static func logo(_ id: String) -> UIImage? {
        guard let name = assets[id] else { return nil }
        return UIImage(named: name)
    }

    private static let assets: [String: String] = {
        guard let url = Bundle.main.url(forResource: "ProviderIconIndex", withExtension: "json"),
              let data = try? Data(contentsOf: url) else { return [:] }
        return (try? JSONDecoder().decode([String: String].self, from: data)) ?? [:]
    }()
}
