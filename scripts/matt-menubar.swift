import AppKit
import Foundation

struct GatewayStatus: Decodable {
    let running: Bool
    let profile: String?
}

final class MattMenuBar: NSObject, NSApplicationDelegate {
    private let repoRoot: String
    private var statusItem: NSStatusItem!
    private let statusLine = NSMenuItem(title: "M.A.T.T. · Checking…", action: nil, keyEquivalent: "")
    private let toggleItem = NSMenuItem(title: "Start M.A.T.T.", action: #selector(toggleGateway), keyEquivalent: "")
    private let unloadItem = NSMenuItem(title: "Free Voice Memory Now", action: #selector(unloadVoice), keyEquivalent: "")
    private var isRunning = false
    private var timer: Timer?

    init(repoRoot: String) {
        self.repoRoot = repoRoot
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        updateBadge(running: false)

        let menu = NSMenu()
        statusLine.isEnabled = false
        toggleItem.target = self
        unloadItem.target = self

        let pairItem = NSMenuItem(title: "Pair iPhone (Show QR)", action: #selector(openPairing), keyEquivalent: "")
        pairItem.target = self
        let setupItem = NSMenuItem(title: "Voice & Hardware Setup…", action: #selector(openWizard), keyEquivalent: "")
        setupItem.target = self
        let quitItem = NSMenuItem(title: "Quit M.A.T.T. (Stop & Close)", action: #selector(quitAll), keyEquivalent: "q")
        quitItem.target = self

        menu.addItem(statusLine)
        menu.addItem(.separator())
        menu.addItem(toggleItem)
        menu.addItem(unloadItem)
        menu.addItem(.separator())
        menu.addItem(pairItem)
        menu.addItem(setupItem)
        menu.addItem(.separator())
        menu.addItem(quitItem)
        statusItem.menu = menu

        if CommandLine.arguments.contains("--start") {
            _ = runControl("start")
        }
        refreshStatus()
        timer = Timer.scheduledTimer(withTimeInterval: 8.0, repeats: true) { [weak self] _ in
            self?.refreshStatus()
        }
    }

    private func updateBadge(running: Bool) {
        guard let button = statusItem.button else { return }
        let symbol = running ? "waveform.circle.fill" : "waveform.circle"
        if let image = NSImage(systemSymbolName: symbol, accessibilityDescription: "M.A.T.T.") {
            image.isTemplate = true
            button.image = image
            button.title = ""
        } else {
            button.title = running ? "M.A.T.T. ●" : "M.A.T.T."
        }
    }

    private func runControl(_ action: String) -> GatewayStatus? {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        task.arguments = ["python3", "-B", "-m", "gateway.control", action, "--json"]
        task.currentDirectoryURL = URL(fileURLWithPath: repoRoot)
        let pipe = Pipe()
        task.standardOutput = pipe
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            task.waitUntilExit()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            return try? JSONDecoder().decode(GatewayStatus.self, from: data)
        } catch {
            return nil
        }
    }

    private func launchBackground(_ args: [String]) {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        task.arguments = args
        task.currentDirectoryURL = URL(fileURLWithPath: repoRoot)
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        try? task.run()
    }

    private func refreshStatus() {
        let status = runControl("status")
        isRunning = status?.running ?? false
        let profile = status?.profile ?? "auto"
        updateBadge(running: isRunning)
        if isRunning {
            statusLine.title = "M.A.T.T. · Running (\(profile))"
            toggleItem.title = "Stop M.A.T.T. (Free Memory)"
            unloadItem.isEnabled = true
        } else {
            statusLine.title = "M.A.T.T. · Stopped (0 GB Memory)"
            toggleItem.title = "Start M.A.T.T."
            unloadItem.isEnabled = false
        }
    }

    @objc private func toggleGateway() {
        _ = runControl(isRunning ? "stop" : "start")
        refreshStatus()
    }

    @objc private func unloadVoice() {
        _ = runControl("unload-vram")
    }

    @objc private func openPairing() {
        launchBackground(["bash", "scripts/pair-computer.sh"])
    }

    @objc private func openWizard() {
        launchBackground(["python3", "-B", "-m", "gateway.setup_wizard", "--web", "--no-open"])
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) {
            if let url = URL(string: "http://127.0.0.1:8797/") {
                NSWorkspace.shared.open(url)
            }
        }
    }

    @objc private func quitAll() {
        timer?.invalidate()
        _ = runControl("stop")
        NSApp.terminate(nil)
    }
}

let root = ProcessInfo.processInfo.environment["MATT_REPO_ROOT"]
    ?? URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent().path
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = MattMenuBar(repoRoot: root)
app.delegate = delegate
app.run()
