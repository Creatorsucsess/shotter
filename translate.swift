// Перевод на устройстве для Shotter. На входе JSON {"text"}, на выходе {"text", "from", "to"} или {"error"}.
// Если языки не скачаны, показывает системный запрос на загрузку. Текст никуда не отправляется.
import AppKit
import NaturalLanguage
import SwiftUI
import Translation

func finish(_ answer: [String: String]) -> Never {
    let data = (try? JSONSerialization.data(withJSONObject: answer)) ?? Data()
    FileHandle.standardOutput.write(data)
    exit(0)
}

/// Язык текста из тех, что умеет система; с русского переводим на английский, с остальных на русский.
@available(macOS 26.0, *)
func languages(for text: String) async -> (Locale.Language, Locale.Language)? {
    let known = await LanguageAvailability().supportedLanguages
    let codes = Set(known.compactMap { $0.languageCode?.identifier })
    let guesser = NLLanguageRecognizer()
    guesser.languageConstraints = codes.map { $0 == "zh" ? NLLanguage.simplifiedChinese : NLLanguage(rawValue: $0) }
    guesser.processString(text)
    guard let found = guesser.dominantLanguage else { return nil }
    return (Locale.Language(identifier: found.rawValue), Locale.Language(identifier: found == .russian ? "en" : "ru"))
}

func reply(_ text: String, _ from: Locale.Language, _ to: Locale.Language) -> Never {
    finish(["text": text, "from": from.minimalIdentifier, "to": to.minimalIdentifier])
}

@available(macOS 26.0, *)
struct DownloadView: View {
    let text: String, from: Locale.Language, to: Locale.Language
    @State private var config: TranslationSession.Configuration?

    var body: some View {
        VStack(spacing: 8) {
            Text("Для перевода нужны языки macOS").font(.headline)
            Text("Система предложит их скачать. Перевод появится сразу после загрузки.")
                .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
        .padding(24)
        .frame(width: 400, height: 130)
        .onAppear { config = .init(source: from, target: to) }
        .translationTask(config) { session in
            do {
                try await session.prepareTranslation()
                reply(try await session.translate(text).targetText, from, to)
            } catch {
                FileHandle.standardError.write(Data("\(error)\n".utf8))
                finish(["error": "cancelled"])
            }
        }
    }
}

final class Closer: NSObject, NSWindowDelegate {
    func windowWillClose(_ notification: Notification) { finish(["error": "cancelled"]) }
}

@available(macOS 26.0, *)
@MainActor
func download(_ text: String, _ from: Locale.Language, _ to: Locale.Language, _ closer: Closer) {
    let window = NSWindow(contentViewController: NSHostingController(rootView: DownloadView(text: text, from: from, to: to)))
    window.title = "Перевод в Shotter"
    window.styleMask = [.titled, .closable]
    window.level = .modalPanel  // выше окна с текстом
    window.delegate = closer
    window.center()
    NSApp.activate(ignoringOtherApps: true)
    window.makeKeyAndOrderFront(nil)
}

@available(macOS 26.0, *)
@MainActor
func run(_ text: String, statusOnly: Bool, _ closer: Closer) async {
    guard let (from, to) = await languages(for: text) else { finish(["error": "unsupported"]) }
    let status = await LanguageAvailability().status(from: from, to: to)
    if statusOnly { finish(["status": "\(status)", "from": from.minimalIdentifier, "to": to.minimalIdentifier]) }
    switch status {
    case .installed:
        do {
            let session = TranslationSession(installedSource: from, target: to)
            reply(try await session.translate(text).targetText, from, to)
        } catch {
            FileHandle.standardError.write(Data("\(error)\n".utf8))
            finish(["error": "failed"])
        }
    case .supported:
        download(text, from, to, closer)
    default:
        finish(["error": "unsupported"])
    }
}

let input = FileHandle.standardInput.readDataToEndOfFile()
let text = ((try? JSONSerialization.jsonObject(with: input)) as? [String: String])?["text"] ?? ""
if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { finish(["error": "empty"]) }
guard #available(macOS 26.0, *) else { finish(["error": "old"]) }
let app = NSApplication.shared
let closer = Closer()
app.setActivationPolicy(.accessory)
let statusOnly = CommandLine.arguments.contains("--status")  // только проверить язык, без окон и загрузки
Task { @MainActor in
    if #available(macOS 26.0, *) { await run(text, statusOnly: statusOnly, closer) }
}
app.run()
