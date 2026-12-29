// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "AgentGateway",
    platforms: [.macOS(.v26)],
    products: [
        .library(name: "GatewayCore", targets: ["GatewayCore"]),
        .executable(name: "GatewayMac", targets: ["GatewayMac"]),
        .executable(name: "agent-gateway", targets: ["GatewayCLI"])
    ],
    targets: [
        .target(name: "GatewayCore"),
        .target(name: "CBlake2"),
        .executableTarget(name: "GatewayMac", dependencies: ["GatewayCore", "CBlake2"]),
        .executableTarget(name: "GatewayCLI", dependencies: ["GatewayCore"]),
        .testTarget(name: "GatewayCoreTests", dependencies: ["GatewayCore"]),
        .testTarget(name: "GatewayMacTests", dependencies: ["GatewayMac"])
    ]
)
