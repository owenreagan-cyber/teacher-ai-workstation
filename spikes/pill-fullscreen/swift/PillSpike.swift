// THROWAWAY SPIKE. Not part of Chief. Answers one question:
// can a native Swift floating pill stay visible over full-screen apps and on every Space,
// without stealing focus from the app you are working in?
//
// Run it with ../run-swift.sh (see ../README.md). It quits by itself after 15 minutes,
// or press Control-C in the Terminal window that started it.

import AppKit

// A borderless panel that can still take typing, so we can test the chat field later.
final class PillPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

// Window level is the first thing to compare. Pass one of: floating, status, popup, saver.
// An unknown word falls back to "status", and the pill's label shows the level actually used.
let knownLevels: [String: NSWindow.Level] = [
    "floating": .floating,
    "status": .statusBar,
    "popup": .popUpMenu,
    "saver": .screenSaver,
]

final class AppDelegate: NSObject, NSApplicationDelegate {
    var panel: PillPanel!
    let levelName: String
    let title = NSTextField(labelWithString: "")
    let front = NSTextField(labelWithString: "")
    var timer: Timer?

    init(levelName: String) {
        self.levelName = levelName
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let size = NSSize(width: 260, height: 76)
        guard let screen = NSScreen.main ?? NSScreen.screens.first else {
            fputs("No display found; nothing to show the pill on.\n", stderr)
            NSApp.terminate(nil)
            return
        }
        let area = screen.visibleFrame
        let origin = NSPoint(x: area.maxX - size.width - 24, y: area.maxY - size.height - 24)

        panel = PillPanel(
            contentRect: NSRect(origin: origin, size: size),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.level = knownLevels[levelName] ?? .statusBar
        // The recipe under test: on every Space, allowed beside a full-screen app,
        // not listed in Cmd-Tab or Mission Control cycling.
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.isMovableByWindowBackground = true
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true

        let glass = NSVisualEffectView(frame: NSRect(origin: .zero, size: size))
        glass.material = .hudWindow
        glass.blendingMode = .behindWindow
        glass.state = .active
        glass.wantsLayer = true
        glass.layer?.cornerRadius = 22
        glass.layer?.masksToBounds = true

        title.stringValue = "Chief  (Swift pill, level: \(levelName))"
        title.font = .systemFont(ofSize: 12, weight: .semibold)
        title.frame = NSRect(x: 14, y: 52, width: size.width - 28, height: 16)

        let field = NSTextField(frame: NSRect(x: 14, y: 26, width: size.width - 28, height: 22))
        field.placeholderString = "type here to test focus"
        field.font = .systemFont(ofSize: 12)

        front.font = .monospacedSystemFont(ofSize: 10, weight: .regular)
        front.textColor = .secondaryLabelColor
        front.frame = NSRect(x: 14, y: 6, width: size.width - 28, height: 14)

        glass.addSubview(title)
        glass.addSubview(field)
        glass.addSubview(front)
        panel.contentView = glass
        panel.orderFrontRegardless()

        // Shows which app is in front. If the pill stole focus, this would say "pillspike".
        // Added in common run-loop modes so the readout keeps updating while you drag the pill.
        let t = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in
            let name = NSWorkspace.shared.frontmostApplication?.localizedName ?? "?"
            self?.front.stringValue = "front app: \(name)"
        }
        RunLoop.main.add(t, forMode: .common)
        timer = t

        // Safety net: never linger.
        DispatchQueue.main.asyncAfter(deadline: .now() + 900) { NSApp.terminate(nil) }
    }
}

let requested = CommandLine.arguments.dropFirst().first ?? "status"
let level = knownLevels[requested] == nil ? "status" : requested
if level != requested { fputs("Unknown level '\(requested)'; using 'status'.\n", stderr) }
let app = NSApplication.shared
app.setActivationPolicy(.accessory) // no Dock icon, no Cmd-Tab entry
let delegate = AppDelegate(levelName: level)
app.delegate = delegate
app.run()
