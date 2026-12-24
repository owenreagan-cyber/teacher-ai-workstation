// swift-tools-version:5.10
// maps-eta: one Apple Maps drive-time lookup for the Chief of Staff commute (commute.eta).
// Built by scripts/cos-build-maps-helper.sh into build/chief-maps-eta.
import PackageDescription

let package = Package(
    name: "maps-eta",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "maps-eta", path: "Sources/maps-eta"),
    ]
)
