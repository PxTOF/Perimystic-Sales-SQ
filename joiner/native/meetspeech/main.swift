// meetspeech: the voice of the call assistant, and a transcriber as a spare. Both are made by Apple and work on this Mac,
// without the internet. The sound goes to the program that started it and to nobody else. English only.
//
//   meetspeech info        -> one JSON line: the English and Hindi voices, and if the transcriber can work here
//
//   meetspeech tts         -> stdin: JSON lines
//                               {"cmd":"say","id":"1","text":"...","voice":"<identifier>","rate":0.5}
//                               {"cmd":"warm","voice":"<identifier>"}
//                               {"cmd":"stop"}       ends the current sentence and every waiting one
//                               {"cmd":"quit"}
//                             stdout: JSON lines
//                               {"type":"ready"}
//                               {"type":"start","id","voice"}
//                               {"type":"audio","id","seq","sr":22050,"b64"}     s16le mono, about 200 ms each
//                               {"type":"done","id","samples","audioMs","firstBufMs","synthMs"}
//                               {"type":"stopped","id"}                           one for each stopped id
//                               {"type":"warmed","voice","ms","ok"}
//                               {"type":"error","id"?,"where","msg"}
//
//   meetspeech stt [opts]  -> stdin:  raw 16 kHz mono s16le PCM
//                             stdout: JSON lines
//                               {"type":"ready","locale","prepareMs","pid"}
//                               {"type":"partial"|"final","text","a0","a1","fin","fed","t"}
//                               {"type":"eof"} {"type":"done"} {"type":"error","where","msg"}
//        --locale en-US            (default en-US, or another English that is on this Mac)
//        --context "word,word"     words that it may hear (optional)
//        --fast                    lower latency, slightly less accurate
//        --no-volatile             no partial results
//
// The voice works on macOS 13 and newer. The transcriber needs macOS 26. Without it "info" says why, and "stt" ends with
// {"type":"error","where":"missing"} and the code 3. setup.sh sets HAS_TRANSCRIBER when the tools of Apple know it.
//
// "t" is milliseconds since the start. The helper ends when stdin closes or when its parent is gone.
// No message holds the words that were said, except "partial" and "final".

import Foundation
import AVFAudio
import Speech
import CoreMedia

setvbuf(stdout, nil, _IOLBF, 1 << 16)
signal(SIGPIPE, SIG_DFL)
let t0 = DispatchTime.now().uptimeNanoseconds
func nowMs() -> Double { Double(DispatchTime.now().uptimeNanoseconds - t0) / 1e6 }
let outLock = NSLock()
func emit(_ obj: [String: Any]) {
    var o = obj
    if o["t"] == nil { o["t"] = (nowMs() * 10).rounded() / 10 }
    guard let d = try? JSONSerialization.data(withJSONObject: o, options: []) else { return }
    outLock.lock()
    FileHandle.standardOutput.write(d + Data([0x0a]))
    outLock.unlock()
}

let args = CommandLine.arguments
let mode = args.count > 1 ? args[1] : "info"
func opt(_ name: String) -> String? {
    if let i = args.firstIndex(of: name), i + 1 < args.count { return args[i + 1] }
    return nil
}
func flag(_ name: String) -> Bool { args.contains(name) }
func ms(_ t: CMTime) -> Double { t.isValid && t.isNumeric ? (t.seconds * 1000).rounded() : -1 }

// Exit if the parent (Node) goes away without closing our stdin.
func watchParent() {
    let parent = getppid()
    Thread.detachNewThread {
        while true {
            Thread.sleep(forTimeInterval: 0.5)
            if getppid() != parent { exit(0) }
        }
    }
}

// MARK: - info
func isEnglish(_ language: String) -> Bool { language.lowercased().hasPrefix("en") }
func isHindi(_ language: String) -> Bool { language.lowercased().hasPrefix("hi-") }

// Why the transcriber cannot work here, or nil when it can.
func whyNoTranscriber() async -> String? {
#if HAS_TRANSCRIBER
    guard #available(macOS 26.0, *) else { return "The transcriber needs macOS 26 or newer." }
    if !SpeechTranscriber.isAvailable { return "This Mac cannot run the transcriber." }
    let there = await SpeechTranscriber.installedLocales.map { $0.identifier(.bcp47) }
    return there.contains(where: isEnglish) ? nil : "macOS has not downloaded the English transcriber yet."
#else
    return "This helper was built without the transcriber. It needs macOS 26 and its developer tools."
#endif
}

func runInfo() async {
    let why = await whyNoTranscriber()
    var o: [String: Any] = ["type": "info", "transcriber": why == nil, "prefer": AVSpeechSynthesisVoice.currentLanguageCode()]
    if let why { o["why"] = why }
#if HAS_TRANSCRIBER
    if #available(macOS 26.0, *) {
        o["locales"] = (await SpeechTranscriber.installedLocales).map { $0.identifier(.bcp47) }.filter(isEnglish).sorted()
    }
#endif
    o["voices"] = AVSpeechSynthesisVoice.speechVoices().filter { isEnglish($0.language) || isHindi($0.language) }.map {
        ["id": $0.identifier, "name": $0.name, "lang": $0.language, "quality": $0.quality.rawValue] as [String: Any]
    }
    emit(o)
}

// MARK: - STT
#if HAS_TRANSCRIBER
final class AtomicDouble: @unchecked Sendable {
    private var v: Double = 0; private let l = NSLock()
    var value: Double { get { l.lock(); defer { l.unlock() }; return v } set { l.lock(); v = newValue; l.unlock() } }
}

@available(macOS 26.0, *)
func runSTT() async {
    let localeId = opt("--locale") ?? "en-US"
    var locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: localeId)) ?? Locale(identifier: localeId)
    let installed = await SpeechTranscriber.installedLocales
    if !isEnglish(locale.identifier(.bcp47)) || !installed.contains(where: { $0.identifier(.bcp47) == locale.identifier(.bcp47) }) {
        // Never download from here. Another English does it too.
        guard let other = installed.first(where: { isEnglish($0.identifier(.bcp47)) }) else {
            emit(["type": "error", "where": "missing", "msg": "The transcriber for \(locale.identifier(.bcp47)) is not on this Mac."])
            exit(3)
        }
        locale = other
    }
    var reporting: Set<SpeechTranscriber.ReportingOption> = flag("--no-volatile") ? [] : [.volatileResults]
    if flag("--fast") { reporting.insert(.fastResults) }
    let transcriber = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: reporting,
                                        attributeOptions: [.audioTimeRange])
    let analyzer = SpeechAnalyzer(modules: [transcriber],
                                  options: .init(priority: .userInitiated, modelRetention: .processLifetime))
    let inFmt = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
    let anFmt = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber], considering: inFmt) ?? inFmt
    if let ctxList = opt("--context"), !ctxList.isEmpty {
        let ctx = AnalysisContext()
        ctx.contextualStrings[.general] = ctxList.split(separator: ",").map { String($0).trimmingCharacters(in: .whitespaces) }
        do { try await analyzer.setContext(ctx) } catch { emit(["type": "error", "where": "setContext", "msg": "\(error)"]) }
    }
    let p0 = nowMs()
    do { try await analyzer.prepareToAnalyze(in: anFmt) } catch {
        emit(["type": "error", "where": "prepareToAnalyze", "msg": "\(error)"]); exit(2)
    }
    emit(["type": "ready", "prepareMs": (nowMs() - p0).rounded(), "locale": locale.identifier(.bcp47),
          "pid": ProcessInfo.processInfo.processIdentifier])

    let converter: AVAudioConverter? = (anFmt == inFmt) ? nil : AVAudioConverter(from: inFmt, to: anFmt)
    let (stream, cont) = AsyncStream<AnalyzerInput>.makeStream()
    let fedMs = AtomicDouble()

    let resultsTask = Task {
        do {
            for try await r in transcriber.results {
                emit(["type": r.isFinal ? "final" : "partial", "text": String(r.text.characters),
                      "a0": ms(r.range.start), "a1": ms(r.range.end), "fin": ms(r.resultsFinalizationTime),
                      "fed": fedMs.value.rounded()])
            }
        } catch { emit(["type": "error", "where": "results", "msg": "\(error)"]) }
    }
    try? await analyzer.start(inputSequence: stream)

    // stdin -> 20 ms buffers
    let reader = Thread {
        let fh = FileHandle.standardInput
        var pending = Data()
        let chunk = 640
        var samplePos: Int64 = 0
        while true {
            let d = fh.availableData
            if d.isEmpty { break }
            pending.append(d)
            while pending.count >= chunk {
                let piece = pending.prefix(chunk); pending.removeFirst(chunk)
                let frames = AVAudioFrameCount(chunk / 2)
                let buf = AVAudioPCMBuffer(pcmFormat: inFmt, frameCapacity: frames)!
                buf.frameLength = frames
                _ = piece.withUnsafeBytes { raw in memcpy(buf.int16ChannelData![0], raw.baseAddress!, chunk) }
                var outBuf: AVAudioPCMBuffer = buf
                if let conv = converter {
                    let cap = AVAudioFrameCount(Double(frames) * anFmt.sampleRate / 16000) + 32
                    let ob = AVAudioPCMBuffer(pcmFormat: anFmt, frameCapacity: cap)!
                    var given = false
                    var err: NSError?
                    conv.convert(to: ob, error: &err) { _, status in
                        if given { status.pointee = .noDataNow; return nil }
                        given = true; status.pointee = .haveData; return buf
                    }
                    outBuf = ob
                }
                let start = CMTime(value: samplePos, timescale: 16000)
                samplePos += Int64(frames)
                cont.yield(AnalyzerInput(buffer: outBuf, bufferStartTime: start))
                fedMs.value = Double(samplePos) / 16.0
            }
        }
        cont.finish()
    }
    reader.start()
    while !reader.isFinished { try? await Task.sleep(for: .milliseconds(20)) }
    emit(["type": "eof", "fed": fedMs.value.rounded()])
    do { try await analyzer.finalizeAndFinishThroughEndOfInput() } catch {
        emit(["type": "error", "where": "finalize", "msg": "\(error)"])
    }
    _ = await resultsTask.result
    emit(["type": "done"])
}
#endif

// MARK: - TTS
// Stopping an AVSpeechSynthesizer mid-sentence makes its next sentence slow (about a second). So a stopped
// sentence is never stopped inside the engine: its output is dropped and it finishes in the background,
// while the next sentence starts at once on another warm engine.
struct Job { let id: String; let text: String; let voice: String?; let rate: Double?; let warm: Bool }

final class Engine {
    let synth = AVSpeechSynthesizer()
    var busy = false
    var gen = 0        // bumped when the running sentence is cancelled
    var runs = 0       // bumped for every sentence started
}

final class TTS: @unchecked Sendable {
    let outRate = 22050.0
    let maxEngines = 4
    lazy var target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: outRate, channels: 1, interleaved: true)!
    var engines: [Engine] = [Engine(), Engine()]
    var queue: [Job] = []
    var current: Job? = nil
    var curEngine: Engine? = nil
    var seq = 0, samples = 0
    var startT = 0.0, firstBufT = -1.0
    var acc = Data()
    var converter: AVAudioConverter? = nil
    var voiceCache: [String: AVSpeechSynthesisVoice] = [:]
    let flushBytes = 4410 * 2   // about 200 ms per audio line

    func voice(_ key: String) -> AVSpeechSynthesisVoice? {
        if let v = voiceCache[key] { return v }
        guard let v = AVSpeechSynthesisVoice(identifier: key), isEnglish(v.language) else { return nil }
        voiceCache[key] = v
        return v
    }

    func handle(_ line: String) {
        guard let d = line.data(using: .utf8), let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else {
            emit(["type": "error", "where": "parse", "msg": "a line was no JSON"]); return
        }
        let cmd = (o["cmd"] as? String) ?? (o["text"] != nil ? "say" : "")
        switch cmd {
        case "say":
            let id = (o["id"] as? String) ?? (o["id"].map { "\($0)" } ?? "u\(Int(nowMs()))")
            queue.append(Job(id: id, text: o["text"] as? String ?? "", voice: o["voice"] as? String,
                             rate: o["rate"] as? Double, warm: false))
            next()
        case "warm":
            let v = o["voice"] as? String
            queue.append(Job(id: "warm:\(v ?? "default")", text: "Okay.", voice: v, rate: nil, warm: true))
            next()
        case "stop":
            stop()
        case "quit":
            exit(0)
        default:
            emit(["type": "error", "where": "cmd", "msg": "unknown command"])
        }
    }

    func stop() {
        var ids: [String] = []
        if let c = current, let e = curEngine {
            ids.append(c.id)
            e.gen += 1                       // drop the rest of its output; the engine frees itself when done
            let run = e.runs
            DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak self] in
                // Safety net: an engine that never finishes is stopped the hard way.
                guard let self, e.busy, e.runs == run else { return }
                e.synth.stopSpeaking(at: .immediate); e.busy = false; self.next()
            }
            current = nil; curEngine = nil
        }
        ids += queue.filter { !$0.warm }.map { $0.id }
        queue = queue.filter { $0.warm }
        for id in ids { emit(["type": "stopped", "id": id]) }
        if ids.isEmpty { emit(["type": "stopped", "id": NSNull()]) }
        next()
    }

    func idleEngine() -> Engine? {
        if let e = engines.first(where: { !$0.busy }) { return e }
        if engines.count < maxEngines { let e = Engine(); engines.append(e); return e }
        return nil
    }

    func next() {
        while current == nil, let job = queue.first {
            var v: AVSpeechSynthesisVoice? = nil
            if let key = job.voice {
                v = voice(key)
                if v == nil {
                    queue.removeFirst()
                    emit(["type": "error", "id": job.id, "where": "voice", "msg": "voice not available: \(key)"])
                    if job.warm { emit(["type": "warmed", "voice": key, "ms": 0, "ok": false]) }
                    else { emit(["type": "done", "id": job.id, "samples": 0, "audioMs": 0, "firstBufMs": -1, "synthMs": 0]) }
                    continue
                }
            }
            let text = job.text.trimmingCharacters(in: .whitespacesAndNewlines)
            if text.isEmpty {
                queue.removeFirst()
                if !job.warm { emit(["type": "done", "id": job.id, "samples": 0, "audioMs": 0, "firstBufMs": -1, "synthMs": 0]) }
                continue
            }
            if job.warm {
                // Warm every idle engine (at least two exist), so a sentence after a stop is warm too.
                let idle = engines.filter { !$0.busy }
                if idle.isEmpty { return }
                queue.removeFirst()
                var left = idle.count
                let t = nowMs()
                for e in idle {
                    e.busy = true; e.runs += 1
                    let u = AVSpeechUtterance(string: text); u.voice = v
                    e.synth.write(u) { [weak self] buffer in
                        DispatchQueue.main.async {
                            guard let self, let pcm = buffer as? AVAudioPCMBuffer, pcm.frameLength == 0 else { return }
                            e.busy = false
                            left -= 1
                            if left == 0 { emit(["type": "warmed", "voice": job.voice ?? "default", "ms": (nowMs() - t).rounded(), "ok": true, "engines": idle.count]) }
                            self.next()
                        }
                    }
                }
                continue
            }
            guard let e = idleEngine() else { return }
            queue.removeFirst()
            let u = AVSpeechUtterance(string: text)
            u.voice = v
            if let r = job.rate { u.rate = Float(r) }
            current = job; curEngine = e; seq = 0; samples = 0; firstBufT = -1; startT = nowMs(); acc = Data()
            converter = nil
            e.busy = true; e.runs += 1
            let g = e.gen
            emit(["type": "start", "id": job.id, "voice": v?.identifier ?? "default", "engine": engines.firstIndex { $0 === e } ?? -1])
            e.synth.write(u) { [weak self] buffer in
                DispatchQueue.main.async { self?.onBuffer(buffer, job: job, engine: e, gen: g) }
            }
        }
    }

    func flush(_ id: String) {
        guard !acc.isEmpty else { return }
        emit(["type": "audio", "id": id, "seq": seq, "sr": Int(outRate), "b64": acc.base64EncodedString()])
        seq += 1
        acc = Data()
    }

    func onBuffer(_ buffer: AVAudioBuffer, job: Job, engine e: Engine, gen: Int) {
        guard let pcm = buffer as? AVAudioPCMBuffer else { return }
        let end = pcm.frameLength == 0
        if gen != e.gen {                      // a cancelled sentence finishing in the background
            if end { e.busy = false; next() }
            return
        }
        if end {
            flush(job.id)
            emit(["type": "done", "id": job.id, "samples": samples, "audioMs": (Double(samples) / outRate * 1000).rounded(),
                  "firstBufMs": firstBufT < 0 ? -1 : (firstBufT - startT).rounded(), "synthMs": (nowMs() - startT).rounded()])
            e.busy = false
            current = nil; curEngine = nil
            next()
            return
        }
        if firstBufT < 0 { firstBufT = nowMs() }
        let f = pcm.format
        var data: Data
        if f.commonFormat == .pcmFormatInt16 && f.channelCount == 1 && f.sampleRate == outRate {
            data = Data(bytes: pcm.int16ChannelData![0], count: Int(pcm.frameLength) * 2)
        } else {
            if converter == nil || converter!.inputFormat != f { converter = AVAudioConverter(from: f, to: target) }
            let cap = AVAudioFrameCount(Double(pcm.frameLength) * outRate / f.sampleRate) + 64
            let ob = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: cap)!
            var given = false
            var err: NSError?
            converter!.convert(to: ob, error: &err) { _, status in
                if given { status.pointee = .noDataNow; return nil }
                given = true; status.pointee = .haveData; return pcm
            }
            if let err { emit(["type": "error", "id": job.id, "where": "convert", "msg": "\(err)"]) }
            data = Data(bytes: ob.int16ChannelData![0], count: Int(ob.frameLength) * 2)
        }
        samples += data.count / 2
        acc.append(data)
        if acc.count >= flushBytes { flush(job.id) }
    }
}

func runTTS() {
    let tts = TTS()
    emit(["type": "ready", "sr": 22050, "pid": ProcessInfo.processInfo.processIdentifier])
    Thread.detachNewThread {
        while let line = readLine(strippingNewline: true) {
            if line.trimmingCharacters(in: .whitespaces).isEmpty { continue }
            DispatchQueue.main.async { tts.handle(line) }
        }
        exit(0)   // stdin closed: the parent is gone or done with us
    }
    dispatchMain()
}

watchParent()
switch mode {
case "stt":
    Task {
        if let why = await whyNoTranscriber() { emit(["type": "error", "where": "missing", "msg": why]); exit(3) }
#if HAS_TRANSCRIBER
        if #available(macOS 26.0, *) { await runSTT() }
#endif
        exit(0)
    }
    dispatchMain()
case "tts":
    runTTS()
default:
    Task { await runInfo(); exit(0) }
    dispatchMain()
}
