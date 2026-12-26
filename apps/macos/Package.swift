// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "Arca",
    platforms: [.macOS(.v26)],
    products: [
        .library(name: "ArcaCore", targets: ["ArcaCore"]),
        .executable(name: "ArcaMac", targets: ["ArcaMac"]),
        .executable(name: "arca", targets: ["ArcaCLI"])
    ],
    targets: [
        .target(name: "ArcaCore"),
        .executableTarget(name: "ArcaMac", dependencies: ["ArcaCore"]),
        .executableTarget(name: "ArcaCLI", dependencies: ["ArcaCore"]),
        .testTarget(name: "ArcaCoreTests", dependencies: ["ArcaCore"]),
        .testTarget(name: "ArcaMacTests", dependencies: ["ArcaMac"])
    ]
)
