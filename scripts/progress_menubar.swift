import AppKit
import Foundation

final class ProgressMenuBar: NSObject {
    private let progressFile: String
    private let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private var timer: Timer?
    private var shouldQuitAt: Date?

    init(progressFile: String) {
        self.progressFile = progressFile
        super.init()
    }

    func start() {
        NSApp.setActivationPolicy(.accessory)

        let menu = NSMenu()
        let quitItem = NSMenuItem(title: "終了", action: #selector(quit), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)
        statusItem.menu = menu
        statusItem.button?.title = "PDF ..."

        timer = Timer.scheduledTimer(
            timeInterval: 0.4,
            target: self,
            selector: #selector(refresh),
            userInfo: nil,
            repeats: true
        )
        refresh()
    }

    @objc private func refresh() {
        guard let text = try? String(contentsOfFile: progressFile, encoding: .utf8) else {
            statusItem.button?.title = "PDF ..."
            return
        }

        let parts = text.trimmingCharacters(in: .whitespacesAndNewlines).split(separator: "|")
        guard parts.count >= 3 else {
            statusItem.button?.title = "PDF ..."
            return
        }

        let state = String(parts[0])
        let current = String(parts[1])
        let total = String(parts[2])

        switch state {
        case "RUNNING":
            statusItem.button?.title = "PDF \(current)/\(total)"
            shouldQuitAt = nil
        case "DONE":
            statusItem.button?.title = "PDF 完了"
            scheduleQuit()
        case "ERROR":
            statusItem.button?.title = "PDF 失敗"
            scheduleQuit()
        default:
            statusItem.button?.title = "PDF \(current)/\(total)"
        }

        if let quitAt = shouldQuitAt, Date() >= quitAt {
            NSApp.terminate(nil)
        }
    }

    private func scheduleQuit() {
        if shouldQuitAt == nil {
            shouldQuitAt = Date().addingTimeInterval(5)
        }
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let progressFile = CommandLine.arguments.dropFirst().first ?? "/tmp/paper-translator-progress.txt"
let controller = ProgressMenuBar(progressFile: progressFile)
controller.start()
app.run()
