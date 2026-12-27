import Foundation

func gatewayValidAssetID(_ value: String) -> Bool {
    let key = value.trimmingCharacters(in: .whitespacesAndNewlines)
    return !key.isEmpty && !key.contains("/") && !key.contains("..")
        && key.unicodeScalars.allSatisfy { !CharacterSet.controlCharacters.contains($0) }
}

func gatewayValidHTTPSEndpoint(_ value: String) -> Bool {
    guard let components = URLComponents(string: value),
          ["http", "https"].contains(components.scheme?.lowercased() ?? ""),
          components.host?.isEmpty == false, components.user == nil, components.password == nil else { return false }
    return true
}

func gatewaySafeCommandArguments(_ value: String) -> Bool {
    let lower = value.lowercased().replacingOccurrences(of: "-", with: "_")
    let sensitiveKeys = ["api_key", "apikey", "access_token", "refresh_token", "password", "secret=", "authorization"]
    guard !sensitiveKeys.contains(where: lower.contains) else { return false }
    return value.range(of: #"(?i)(sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{12,})"#, options: .regularExpression) == nil
}

func gatewayValidModelDefinition(name: String, modelID: String, providerID: String, knownProviderIDs: [String]) -> Bool {
    !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        && !modelID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        && knownProviderIDs.contains(providerID)
}
