import SwiftUI

struct GatewaySettingsView: View {
    @Bindable var store: LibraryStore

    var body: some View {
        Form {
            Toggle("Animate connection pulses", isOn: Binding(
                get: { UserDefaults.standard.object(forKey: "pulses") as? Bool ?? true },
                set: { UserDefaults.standard.set($0, forKey: "pulses") }
            ))
            Text("The system Reduce Motion setting takes priority.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(24)
        .frame(width: 440)
    }
}
