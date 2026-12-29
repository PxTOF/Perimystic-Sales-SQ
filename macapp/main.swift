// Perimystic Sales SQ: a Mac window around the local app. It starts the server itself and ends it when you quit.
import AppKit
import AVFoundation
import Speech
import WebKit

let appName = "Perimystic Sales SQ"
let healthName = "perimystic-sales-sq"
let usualPort = 8791
let retryScheme = "sales-sq-retry"  // used only by the button on our own message page
let settings = ProcessInfo.processInfo.environment

/// Your private data. The same folder and the same settings as the sales-sq script.
let dataFolder: URL = {
    if let path = settings["BRAIN_HOME"], !path.isEmpty { return URL(fileURLWithPath: path, isDirectory: true) }
    return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Perimystic-Sales-SQ-Data")
}()
let windowFile = dataFolder.appendingPathComponent("window.pid")  // tells sales-sq stop which window to close
let keyFile = dataFolder.appendingPathComponent("window.key")  // made by the server at each start, before it answers
let keyCookie = "sales_sq_window"  // the same name as in src/brain/gate.py

/// Settled once at the start, before any page loads.
var port = usualPort
var baseURL: URL { URL(string: "http://127.0.0.1:\(port)/")! }
var healthURL: URL { URL(string: "http://127.0.0.1:\(port)/health")! }

func makeFolder(_ folder: URL) throws {
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
}

/// The port of a server that was started before, as written down by the sales-sq script.
func notedPort() -> Int? {
    let text = (try? String(contentsOf: dataFolder.appendingPathComponent("app.pid"), encoding: .utf8)) ?? ""
    let lines = text.split(separator: "\n")
    guard lines.count > 1, let number = Int(lines[1]), (1...65535).contains(number) else { return nil }
    return number
}

let startLimit: TimeInterval = 60

// MARK: Server

enum Health { case ours, other, nothing }

final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

final class Server {
    private var process: Process?
    private var group: pid_t = 0
    private var logStart: UInt64 = 0
    private(set) var logFile: URL?

    private let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 3
        config.timeoutIntervalForResource = 3
        config.connectionProxyDictionary = [:]
        return URLSession(configuration: config, delegate: NoRedirects(), delegateQueue: nil)
    }()

    var childIsRunning: Bool { process?.isRunning ?? false }

    /// The folder holding the app. When only the app was moved: the folder where it was built.
    static func projectFolder() -> URL? {
        var places = [Bundle.main.bundleURL.deletingLastPathComponent()]
        if let built = Bundle.main.object(forInfoDictionaryKey: "SalesSQFolder") as? String {
            places.append(URL(fileURLWithPath: built, isDirectory: true))
        }
        return places.first { folder in
            ["sales-sq", "src/brain/app.py"].allSatisfy {
                FileManager.default.fileExists(atPath: folder.appendingPathComponent($0).path)
            }
        }
    }

    /// Answers on the main queue.
    func check(_ done: @escaping (Health) -> Void) {
        session.dataTask(with: healthURL) { data, response, error in
            var result = Health.other
            if let error = error as? URLError, error.code == .cannotConnectToHost {
                result = .nothing
            } else if (response as? HTTPURLResponse)?.statusCode == 200, let data,
                      let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                      json["app"] as? String == healthName {
                result = .ours
            }
            DispatchQueue.main.async { done(result) }
        }.resume()
    }

    /// The sales-sq script with these words, and with the same data folder and port as this window.
    private static func script(_ word: String, in folder: URL) -> Process {
        let child = Process()
        child.executableURL = URL(fileURLWithPath: "/bin/bash")
        child.arguments = [folder.appendingPathComponent("sales-sq").path, word]
        child.currentDirectoryURL = folder
        child.standardInput = FileHandle.nullDevice
        var env = settings
        env["BRAIN_HOME"] = dataFolder.path
        env["BRAIN_PORT"] = String(port)
        env["PYTHONUNBUFFERED"] = "1"
        child.environment = env
        return child
    }

    /// Whether the call assistant is in a call. Asked once, when the app quits. No answer within three seconds counts as no.
    func inCall() -> Bool {
        let done = DispatchSemaphore(value: 0)
        var found = false
        session.dataTask(with: healthURL) { data, response, _ in
            if (response as? HTTPURLResponse)?.statusCode == 200, let data,
               let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any], json["app"] as? String == healthName {
                found = json["in_call"] as? Bool == true
            }
            done.signal()
        }.resume()
        return done.wait(timeout: .now() + 3) == .success && found
    }

    /// Whether the Sender is at work. Asked once, when the app quits. No answer counts as no.
    func senderWorks() -> Bool {
        guard let folder = Server.projectFolder() else { return false }
        let child = Server.script("status", in: folder)
        let pipe = Pipe()
        child.standardOutput = pipe
        child.standardError = FileHandle.nullDevice
        guard (try? child.run()) != nil else { return false }
        let said = String(decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        return said.contains("Sender: working")
    }

    func start(in folder: URL) throws {
        let files = FileManager.default
        let logs = dataFolder.appendingPathComponent("logs")
        try makeFolder(logs)
        let log = logs.appendingPathComponent("app.log")
        if !files.fileExists(atPath: log.path) { files.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600]) }
        let handle = try FileHandle(forWritingTo: log)
        defer { try? handle.close() }
        logStart = try handle.seekToEnd()
        if logStart > 5_000_000 {
            try handle.truncate(atOffset: 0)
            logStart = 0
        }
        logFile = log

        let child = Server.script("serve", in: folder)
        child.standardOutput = handle
        child.standardError = handle
        try child.run()
        process = child
        // Process gives the child its own group. Signalling the group also reaches
        // a server that the bash script started without exec.
        let id = getpgid(child.processIdentifier)
        group = id == child.processIdentifier ? id : 0
    }

    /// Ends only what start() launched: SIGTERM, then SIGKILL after 3 seconds.
    func stop() {
        guard let child = process else { return }
        process = nil
        let target = group > 0 ? -group : child.processIdentifier
        func alive() -> Bool { group > 0 ? kill(target, 0) == 0 : child.isRunning }
        guard alive() else { return }
        kill(target, SIGTERM)
        let deadline = Date().addingTimeInterval(3)
        while alive() && Date() < deadline { usleep(50_000) }
        if alive() { kill(target, SIGKILL) }
    }

    /// The last lines written since the most recent start.
    func logTail(lines: Int = 25) -> String {
        guard let logFile, let handle = try? FileHandle(forReadingFrom: logFile) else { return "" }
        defer { try? handle.close() }
        let end = (try? handle.seekToEnd()) ?? 0
        try? handle.seek(toOffset: max(min(logStart, end), end > 16_000 ? end - 16_000 : 0))
        let text = String(decoding: (try? handle.readToEnd()) ?? Data(), as: UTF8.self)
        return text.split(separator: "\n", omittingEmptySubsequences: false).suffix(lines)
            .joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

// MARK: Links

func isLocal(_ url: URL) -> Bool {
    url.scheme?.lowercased() == "http" && url.host == "127.0.0.1" && url.port == port && url.user == nil
}

/// Links to other websites open in the normal browser. The app itself never does.
func openOutside(_ url: URL) {
    guard ["http", "https", "mailto"].contains(url.scheme?.lowercased() ?? ""),
          !["127.0.0.1", "localhost", "::1", "[::1]"].contains(url.host?.lowercased() ?? "") else { return }
    NSWorkspace.shared.open(url)
}

// MARK: Listening

/// One piece of speech with its own recognition.
final class Piece {
    let request = SFSpeechAudioBufferRecognitionRequest()
    let began = ProcessInfo.processInfo.systemUptime
    private(set) var changed = ProcessInfo.processInfo.systemUptime
    private var kept = "", now = ""
    var task: SFSpeechRecognitionTask?
    var done = false
    var words: String { kept.isEmpty ? now : now.isEmpty ? kept : "\(kept) \(now)" }

    /// The recognition sends the whole text again and again. After a short break it can also begin again with an empty text.
    /// Then the words from before are kept, so they are not lost.
    func hear(_ text: String) {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, text != now else { return }
        let new = Piece.plain(text), old = Piece.plain(now), before = Piece.plain(kept)
        if !before.isEmpty && new.starts(with: before) { kept = "" } else if old.count > 1 && new.count * 2 <= old.count { kept = words }
        now = text
        changed = ProcessInfo.processInfo.systemUptime
    }

    private static func plain(_ text: String) -> [String] {
        text.lowercased().components(separatedBy: CharacterSet.alphanumerics.inverted).filter { !$0.isEmpty }
    }
}

/// Hands the sound to the piece that is open now. The sound comes on a thread of its own, so a lock keeps the order.
final class SoundPipe: @unchecked Sendable {
    private let lock = NSLock()
    private var open: SFSpeechAudioBufferRecognitionRequest?

    func add(_ sound: AVAudioPCMBuffer) {
        lock.lock()
        defer { lock.unlock() }
        open?.append(sound)
    }

    /// From now on the sound goes to the next one. Nothing falls between the two.
    func turn(to next: SFSpeechAudioBufferRecognitionRequest?) {
        lock.lock()
        defer { lock.unlock() }
        open?.endAudio()
        open = next
    }
}

/// The microphone for the live call helper. It starts only when you press Start listening. This Mac itself writes the words down.
/// No sound leaves the Mac, and neither sound nor words go into a file or a log. All of it runs on the main queue, only the sound does not.
final class Listener {
    private let pause = 1.2  // seconds without a new word end a piece
    private let longest = 50.0  // seconds, for somebody who talks without a break
    private let patience = 2.0  // seconds to wait for the last words of a piece
    private let state: (Bool, String) -> Void
    private let heard: (String, Bool) -> Void
    private let pipe = SoundPipe()
    private var on = false
    private var asking = false
    private var turn = 0  // answers that belong to an earlier start do not count
    private var speech: SFSpeechRecognizer?
    private var engine: AVAudioEngine?
    private var changes: NSObjectProtocol?
    private var timer: Timer?
    private var awake: NSObjectProtocol?
    private var pieces: [Piece] = []  // the last one is open, the ones before it wait for their last words
    private var failures = 0

    init(state: @escaping (Bool, String) -> Void, heard: @escaping (String, Bool) -> Void) {
        self.state = state
        self.heard = heard
    }

    /// macOS asks its two questions here, at your press, and never before.
    func start() {
        guard !on, !asking else { return }
        asking = true
        turn += 1
        let mine = turn
        if SFSpeechRecognizer.authorizationStatus() == .notDetermined || AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
            state(false, "Your Mac asks you for permission now. Press Allow if you want this app to listen.")
        }
        SFSpeechRecognizer.requestAuthorization { answer in
            DispatchQueue.main.async {
                guard mine == self.turn else { return }
                if answer == .restricted { return self.stop("This Mac does not allow speech recognition. Type or paste what they say.") }
                guard answer == .authorized else { return self.stop(Listener.refused("Speech Recognition")) }
                guard let speech = Listener.english() else {
                    return self.stop("This Mac cannot write down English by itself yet, so it does not listen. Open System Settings, then Keyboard, and switch on Dictation with English. Then try again. Until then, type or paste what they say.")
                }
                self.speech = speech
                AVCaptureDevice.requestAccess(for: .audio) { yes in
                    DispatchQueue.main.async {
                        guard mine == self.turn else { return }
                        guard yes else { return self.stop(Listener.refused("Microphone")) }
                        self.begin()
                    }
                }
            }
        }
    }

    /// Ends at once. The words that are already written down still go to the page, unless the page is gone.
    func stop(_ say: String = "", keep: Bool = true) {
        let was = on || asking
        turn += 1
        on = false
        asking = false
        timer?.invalidate()
        timer = nil
        closeMicrophone()
        pipe.turn(to: nil)
        let rest = pieces
        pieces = []
        for piece in rest {
            piece.task?.cancel()
            if keep && !piece.words.isEmpty { heard(piece.words, true) }
        }
        speech = nil
        if let awake { ProcessInfo.processInfo.endActivity(awake) }
        awake = nil
        if was { state(false, say) }
    }

    private static func refused(_ list: String) -> String {
        "Your Mac does not let this app listen. Open System Settings, then Privacy & Security, then \(list), and switch on \(appName). Your Mac may ask you to open the app again. Then press Start listening."
    }

    /// The English of this Mac, or American English. Only when the Mac can do it alone, without the internet.
    private static func english() -> SFSpeechRecognizer? {
        for name in [Locale.preferredLanguages.first ?? "", "en-US"] where name.lowercased().hasPrefix("en-") {
            // For a language it does not know, macOS can hand out another one. So the answer is checked too.
            if let found = SFSpeechRecognizer(locale: Locale(identifier: name)), found.supportsOnDeviceRecognition,
               found.locale.identifier.lowercased().hasPrefix("en") { return found }
        }
        return nil
    }

    private func begin() {
        guard openMicrophone() else { return stop("The microphone did not start. Look if one is connected, and try again.") }
        asking = false
        on = true
        failures = 0
        awake = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep, reason: "Listening in a call")
        nextPiece()
        let timer = Timer(timeInterval: 0.2, repeats: true) { [weak self] _ in self?.look() }
        RunLoop.main.add(timer, forMode: .common)
        self.timer = timer
        state(true, "This Mac listens now. It understands only English.")
    }

    private func openMicrophone() -> Bool {
        closeMicrophone()
        guard AVCaptureDevice.default(for: .audio) != nil else { return false }
        let engine = AVAudioEngine()
        let input = engine.inputNode, format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else { return false }
        input.installTap(onBus: 0, bufferSize: 2048, format: format) { [pipe] sound, _ in pipe.add(sound) }
        engine.prepare()
        self.engine = engine
        guard (try? engine.start()) != nil else {
            closeMicrophone()
            return false
        }
        // Headphones that come or go stop the engine. Then it starts again with the new microphone.
        changes = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                guard let self, self.on, self.engine === engine, !engine.isRunning else { return }
                if !self.openMicrophone() { self.stop("The microphone went away, so this Mac does not listen any more. Press Start listening to try again.") }
            }
        }
        return true
    }

    private func closeMicrophone() {
        if let changes { NotificationCenter.default.removeObserver(changes) }
        changes = nil
        engine?.inputNode.removeTap(onBus: 0)
        engine?.stop()
        engine = nil
    }

    /// Opens a new piece, and ends the sound of the one before. That one still gets its last words.
    private func nextPiece() {
        guard on, let speech else { return }
        if let last = pieces.last {
            DispatchQueue.main.asyncAfter(deadline: .now() + patience) { [weak self] in self?.finish(last) }
        }
        let piece = Piece()
        piece.request.requiresOnDeviceRecognition = true  // the sound stays on this Mac
        piece.request.shouldReportPartialResults = true
        piece.request.addsPunctuation = true
        piece.request.taskHint = .dictation
        pieces.append(piece)
        pipe.turn(to: piece.request)
        piece.task = speech.recognitionTask(with: piece.request) { [weak self, weak piece] result, error in
            guard let self, let piece, self.pieces.contains(where: { $0 === piece }), !piece.done else { return }
            if let result {
                piece.hear(result.bestTranscription.formattedString)
                self.showWords()
            }
            guard error != nil || result?.isFinal == true else { return }
            if piece === self.pieces.last {  // the recognition ended by itself
                let silence = error == nil || (error as NSError?)?.code == 1110  // nobody spoke, and that is fine
                let quick = ProcessInfo.processInfo.systemUptime - piece.began < 1
                self.failures = piece.words.isEmpty && (quick || !silence) ? self.failures + 1 : 0
                if self.failures > 3 {
                    return self.stop("The speech recognition of this Mac does not work now. Open System Settings, then Keyboard, and look if Dictation is on. Until then, type or paste what they say.")
                }
                self.nextPiece()
            }
            self.finish(piece)
        }
    }

    private func look() {
        guard let piece = pieces.last else { return }
        let now = ProcessInfo.processInfo.systemUptime
        if (!piece.words.isEmpty && now - piece.changed >= pause) || now - piece.began >= longest { nextPiece() }
    }

    /// Finished pieces go to the page in the order in which they were said.
    private func finish(_ piece: Piece) {
        guard !piece.done, pieces.contains(where: { $0 === piece }) else { return }
        piece.done = true
        while let first = pieces.first, first.done {
            pieces.removeFirst()
            first.task?.cancel()
            if !first.words.isEmpty { heard(first.words, true) }
        }
        showWords()
    }

    private func showWords() {
        let words = pieces.map(\.words).filter { !$0.isEmpty }.joined(separator: " ")
        if !words.isEmpty { heard(words, false) }
    }
}

// MARK: App

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private let server = Server()
    private lazy var listener = Listener(state: { [weak self] on, say in
        self?.window.subtitle = on ? "Listening" : ""
        self?.tell("sales-sq-listen", ["on": on, "say": say])
    }, heard: { [weak self] text, done in self?.tell("sales-sq-heard", ["text": text, "done": done]) })
    private var window: NSWindow!
    private var web: WKWebView!
    private var busy = false
    private var showingMessage = false
    private var askBeforeQuit = true
    private var readKeyAgain = false
    private var signals: [DispatchSourceSignal] = []

    func applicationDidFinishLaunching(_ note: Notification) {
        NSApp.mainMenu = makeMenu()
        try? makeFolder(dataFolder)
        try? "\(ProcessInfo.processInfo.processIdentifier)\n".write(to: windowFile, atomically: true, encoding: .utf8)

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()  // no copy of your pages stays on the disk
        config.userContentController.add(self, name: "printPage")  // the button "Print this page"
        config.userContentController.add(self, name: "listen")  // the button "Start listening" in a call
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = true

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = appName
        window.isReleasedWhenClosed = false
        window.tabbingMode = .disallowed
        window.minSize = NSSize(width: 480, height: 360)
        window.contentView = web
        window.delegate = self
        if !window.setFrameUsingName("Main") { window.center() }
        window.setFrameAutosaveName("Main")
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(web)
        NSApp.activate(ignoringOtherApps: true)

        // A plain kill or a Ctrl+C should also clean up the child.
        for number in [SIGTERM, SIGINT] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
            source.setEventHandler {
                self.askBeforeQuit = false
                NSApp.terminate(nil)
            }
            source.resume()
            signals.append(source)
        }

        settlePort()
    }

    /// The port from the settings, or that of a server that already runs, or the usual one.
    private func settlePort() {
        if let given = settings["BRAIN_PORT"], !given.isEmpty {
            guard let number = Int(given), (1...65535).contains(number) else {
                return showMessage("The port is not valid", "BRAIN_PORT must be a number, like 8791. Quit the app and start it again.")
            }
            port = number
            return addLoadRules()
        }
        guard let noted = notedPort(), noted != usualPort else { return addLoadRules() }
        port = noted
        server.check { health in
            if health != .ours { port = usualPort }
            self.addLoadRules()
        }
    }

    /// A click in the Dock, or Start.command while the app is open.
    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        if showingMessage { begin() } else if !busy {
            server.check { if $0 == .nothing && !self.busy { self.begin() } }
        }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    /// The Sender is a program of its own and goes on when this window closes.
    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        guard askBeforeQuit else { return .terminateNow }
        if server.inCall(), !quits("The assistant is in a call", "When you quit, it leaves the call and saves the notes.", "Quit and leave the call") {
            return .terminateCancel
        }
        if server.senderWorks(), !quits("The Sender is still at work", "When you quit, it goes on and sends the emails you said yes to. To stop it, go back, open More tools, then Sending, and press Stop all email.", "Quit, keep sending") {
            return .terminateCancel
        }
        return .terminateNow
    }

    /// Asks once more. Go back is the first button, so the Return key does not quit.
    private func quits(_ title: String, _ text: String, _ button: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: "Go back")
        alert.addButton(withTitle: button)
        if alert.runModal() == .alertSecondButtonReturn { return true }
        window.makeKeyAndOrderFront(nil)
        return false
    }

    func windowWillClose(_ note: Notification) { listener.stop("This Mac stopped listening, because you closed the window.") }

    func applicationWillTerminate(_ note: Notification) {
        listener.stop(keep: false)
        window?.orderOut(nil)
        server.stop()
        let mine = "\(ProcessInfo.processInfo.processIdentifier)\n"
        if (try? String(contentsOf: windowFile, encoding: .utf8)) == mine { try? FileManager.default.removeItem(at: windowFile) }
    }

    /// Page parts such as images, scripts and requests may also come only from the local server.
    private func addLoadRules() {
        let rules = """
        [{"trigger":{"url-filter":"^https?://"},"action":{"type":"block"}},
         {"trigger":{"url-filter":"^wss?://"},"action":{"type":"block"}},
         {"trigger":{"url-filter":"^http://127\\\\.0\\\\.0\\\\.1:\(port)/"},"action":{"type":"ignore-previous-rules"}},
         {"trigger":{"url-filter":"^ws://127\\\\.0\\\\.0\\\\.1:\(port)/"},"action":{"type":"ignore-previous-rules"}}]
        """
        WKContentRuleListStore.default().compileContentRuleList(forIdentifier: "local-only", encodedContentRuleList: rules) { list, error in
            DispatchQueue.main.async {
                guard let list else {
                    self.showMessage("The app could not set up its safety rules",
                                     "Please quit and open it again.", log: error?.localizedDescription ?? "")
                    return
                }
                self.web.configuration.userContentController.add(list)
                self.begin()
            }
        }
    }

    // MARK: Starting

    private func begin() {
        guard !busy else { return }
        busy = true
        showMessage("Starting...", "Getting Sales SQ ready. This can take a few seconds.")
        firstCheck(triesLeft: 2)
    }

    private func firstCheck(triesLeft: Int) {
        server.check { health in
            if health == .ours { return self.loadApp() }
            // Still starting from last time: keep waiting for it, never start a second one.
            if self.server.childIsRunning { return self.poll(until: Date().addingTimeInterval(startLimit)) }
            if health == .nothing { return self.launch() }
            if triesLeft > 0 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.firstCheck(triesLeft: triesLeft - 1) }
                return
            }
            self.fail("Another program is using port \(port)",
                      "Sales SQ needs that port, but something else is answering there. Close the other program, then try again.")
        }
    }

    private func launch() {
        guard let folder = Server.projectFolder() else {
            return fail("The project folder was not found",
                        "Put this app back in the folder where you installed it, next to Start.command, and press Try again. If you moved or deleted that folder, double-click Install.command in the folder you use now.")
        }
        do {
            server.stop()  // clears anything left behind by a start that failed
            try server.start(in: folder)
        } catch {
            return fail("Sales SQ could not be started",
                        "The Mac could not run the file sales-sq in \(folder.path), or could not write in your data folder.", log: error.localizedDescription)
        }
        poll(until: Date().addingTimeInterval(startLimit))
    }

    private func poll(until deadline: Date) {
        let running = server.childIsRunning  // read before the check, so a late answer still counts
        server.check { health in
            if health == .ours { return self.loadApp() }
            if !running {
                return self.fail("Sales SQ stopped while starting",
                                 "It closed before it was ready. The last lines of its log are below.", log: self.server.logTail())
            }
            if Date() > deadline {
                return self.fail("Sales SQ is taking too long",
                                 "It did not answer within 60 seconds. Try again to keep waiting, or quit the app and open it again for a fresh start.",
                                 log: self.server.logTail())
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self.poll(until: deadline) }
        }
    }

    /// The server shows its pages only to a window that knows its secret. So no other program can press your buttons.
    private func loadApp() {
        let key = ((try? String(contentsOf: keyFile, encoding: .utf8)) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let show = {
            self.busy = false
            self.showingMessage = false
            self.web.load(URLRequest(url: baseURL))
        }
        guard !key.isEmpty, let cookie = HTTPCookie(properties: [
            .name: keyCookie, .value: key, .domain: "127.0.0.1", .path: "/", HTTPCookiePropertyKey("HttpOnly"): "TRUE",
        ]) else { return show() }
        web.configuration.websiteDataStore.httpCookieStore.setCookie(cookie, completionHandler: show)
    }

    private func fail(_ title: String, _ text: String, log: String = "") {
        busy = false
        showMessage(title, text, log: log, retry: true)
    }

    private func showMessage(_ title: String, _ text: String, log: String = "", retry: Bool = false) {
        func safe(_ s: String) -> String {
            s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
                .replacingOccurrences(of: ">", with: "&gt;")
        }
        showingMessage = true
        web.loadHTMLString("""
        <!doctype html><html lang="en"><head><meta charset="utf-8"><title>\(safe(title))</title>
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
        <style>
        body{margin:0;min-height:100vh;display:grid;place-items:center;background:#faf7ef;color:#1b1a17;font:16px/1.5 -apple-system,sans-serif}
        main{width:min(640px,86vw)} h1{font-size:30px;line-height:1.2;margin:0 0 10px} p{margin:0 0 20px}
        pre{background:#1b1a17;color:#faf7ef;padding:14px;border-radius:10px;max-height:40vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 ui-monospace,monospace}
        a{display:inline-block;background:#cdea6a;color:#1f2a00;font-weight:600;text-decoration:none;padding:10px 18px;border-radius:10px}
        </style></head><body><main><h1>\(safe(title))</h1><p>\(safe(text))</p>
        \(log.isEmpty ? "" : "<pre>\(safe(log))</pre>")
        \(retry ? "<a role=\"button\" href=\"\(retryScheme):now\">Try again</a>" : "")
        </main></body></html>
        """, baseURL: nil)
    }

    // MARK: What may load

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        let scheme = url.scheme?.lowercased() ?? ""

        // New windows go on to createWebViewWith, which sends other websites to the browser.
        guard let frame = action.targetFrame else {
            return decisionHandler(["http", "https", "mailto"].contains(scheme) ? .allow : .cancel)
        }
        if isLocal(url) || url.absoluteString == "about:blank" || (!frame.isMainFrame && url.absoluteString == "about:srcdoc") {
            return decisionHandler(.allow)
        }
        decisionHandler(.cancel)
        if scheme == retryScheme {
            if showingMessage { begin() }
        } else if frame.isMainFrame || action.navigationType == .linkActivated {
            openOutside(url)
        }
    }

    /// 401 means that the secret of this window is not the one of the server any more. The window then reads it again, one time.
    func webView(_ webView: WKWebView, decidePolicyFor answer: WKNavigationResponse,
                 decisionHandler: @escaping @MainActor @Sendable (WKNavigationResponsePolicy) -> Void) {
        let refused = answer.isForMainFrame && (answer.response as? HTTPURLResponse)?.statusCode == 401
        let again = refused && !readKeyAgain
        readKeyAgain = refused
        decisionHandler(answer.canShowMIMEType && !again ? .allow : .cancel)
        if again { loadApp() }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = action.request.url else { return nil }
        if isLocal(url) { web.load(action.request) } else { openOutside(url) }
        return nil
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let error = error as NSError
        // Cancelled loads, and links we sent to the browser, are not failures.
        guard error.domain == NSURLErrorDomain, error.code != NSURLErrorCancelled, !showingMessage, !busy else { return }
        fail("Sales SQ is not answering", "It may have stopped. Try again to start it.", log: server.logTail())
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        listener.stop(keep: false)
        reload(nil)
    }

    /// Another page, or the same one again: the call is not on the screen any more, so the microphone goes off.
    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) { listener.stop(keep: false) }

    // MARK: Dialogs

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor @Sendable ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    private func dialog(_ text: String, cancel: Bool) -> NSAlert {
        let alert = NSAlert()
        alert.messageText = appName
        alert.informativeText = text
        alert.addButton(withTitle: "OK")
        if cancel { alert.addButton(withTitle: "Cancel") }
        return alert
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor @Sendable () -> Void) {
        dialog(message, cancel: false).beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor @Sendable (Bool) -> Void) {
        dialog(message, cancel: true).beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor @Sendable (String?) -> Void) {
        let alert = dialog(prompt, cancel: true)
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.window.initialFirstResponder = field
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    // MARK: Menu

    @objc func reload(_ sender: Any?) {
        if showingMessage { begin() } else if web.url == nil { loadApp() } else { web.reload() }
    }
    @objc func goBack(_ sender: Any?) { if !showingMessage { web.goBack() } }
    @objc func goForward(_ sender: Any?) { if !showingMessage { web.goForward() } }
    @objc func zoomIn(_ sender: Any?) { web.pageZoom = min(web.pageZoom * 1.1, 3) }
    @objc func zoomOut(_ sender: Any?) { web.pageZoom = max(web.pageZoom / 1.1, 0.5) }
    @objc func actualSize(_ sender: Any?) { web.pageZoom = 1 }

    /// Opens the print window of the Mac. Nothing is printed before you press Print there.
    @objc func printPage(_ sender: Any?) {
        if showingMessage { return }
        let work = web.printOperation(with: NSPrintInfo.shared)
        work.view?.frame = web.bounds  // without a size the pages stay empty
        work.runModal(for: window, delegate: nil, didRun: nil, contextInfo: nil)
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame else { return }
        if message.name == "printPage" { printPage(nil) }
        if message.name == "listen", callIsOpen, let from = message.frameInfo.request.url, isLocal(from) {
            switch (message.body as? [String: Any])?["do"] as? String {
            case "start": listener.start()
            case "stop": listener.stop()
            default: break
            }
        }
    }

    /// Only the page of the live call helper may use the microphone.
    private var callIsOpen: Bool {
        guard !showingMessage, let url = web.url else { return false }
        return isLocal(url) && url.path == "/meet"
    }

    /// Hands something to the page as an event. The words travel as data and never as code.
    private func tell(_ name: String, _ detail: [String: Any]) {
        guard callIsOpen else { return }
        web.callAsyncJavaScript("document.dispatchEvent(new CustomEvent(name, { detail }))", arguments: ["name": name, "detail": detail],
                                in: nil, in: .page)
    }

    private func makeMenu() -> NSMenu {
        let bar = NSMenu()
        func menu(_ title: String) -> NSMenu {
            let item = NSMenuItem()
            let menu = NSMenu(title: title)
            item.submenu = menu
            bar.addItem(item)
            return menu
        }
        @discardableResult
        func add(_ menu: NSMenu, _ title: String, _ action: Selector, _ key: String = "",
                 _ flags: NSEvent.ModifierFlags = .command, target: AnyObject? = nil) -> NSMenuItem {
            let item = menu.addItem(withTitle: title, action: action, keyEquivalent: key)
            item.keyEquivalentModifierMask = flags
            item.target = target
            return item
        }

        let app = menu(appName)
        add(app, "About \(appName)", #selector(NSApplication.orderFrontStandardAboutPanel(_:)))
        app.addItem(.separator())
        add(app, "Hide \(appName)", #selector(NSApplication.hide(_:)), "h")
        add(app, "Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option])
        add(app, "Show All", #selector(NSApplication.unhideAllApplications(_:)))
        app.addItem(.separator())
        add(app, "Quit \(appName)", #selector(NSApplication.terminate(_:)), "q")

        let file = menu("File")
        add(file, "Print...", #selector(printPage(_:)), "p", target: self)

        let edit = menu("Edit")
        add(edit, "Undo", Selector(("undo:")), "z")
        add(edit, "Redo", Selector(("redo:")), "z", [.command, .shift])
        edit.addItem(.separator())
        add(edit, "Cut", #selector(NSText.cut(_:)), "x")
        add(edit, "Copy", #selector(NSText.copy(_:)), "c")
        add(edit, "Paste", #selector(NSText.paste(_:)), "v")
        add(edit, "Select All", #selector(NSText.selectAll(_:)), "a")

        let view = menu("View")
        add(view, "Reload", #selector(reload(_:)), "r", target: self)
        add(view, "Back", #selector(goBack(_:)), "[", target: self)
        add(view, "Forward", #selector(goForward(_:)), "]", target: self)
        view.addItem(.separator())
        add(view, "Actual Size", #selector(actualSize(_:)), "0", target: self)
        add(view, "Zoom In", #selector(zoomIn(_:)), "+", target: self)
        let plain = add(view, "Zoom In", #selector(zoomIn(_:)), "=", target: self)  // Cmd and = without Shift
        plain.isHidden = true
        plain.allowsKeyEquivalentWhenHidden = true
        add(view, "Zoom Out", #selector(zoomOut(_:)), "-", target: self)

        let windows = menu("Window")
        add(windows, "Minimize", #selector(NSWindow.performMiniaturize(_:)), "m")
        add(windows, "Zoom", #selector(NSWindow.performZoom(_:)))
        add(windows, "Close", #selector(NSWindow.performClose(_:)), "w")
        NSApp.windowsMenu = windows
        return bar
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
