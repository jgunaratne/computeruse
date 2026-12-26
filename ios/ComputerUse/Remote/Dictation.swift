import AVFoundation
import Combine
import Speech

/// Speech to text for tasks and instructions. Adapted from ghost-mac's SpeechRecognizer.
@MainActor
final class Dictation: ObservableObject {
    @Published private(set) var isRecording = false
    @Published var errorMessage: String?

    private let engine = AVAudioEngine()
    private let recognizer = SFSpeechRecognizer()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?

    /// `onText` receives the whole transcript so far, each time it changes.
    func toggle(onText: @escaping (String) -> Void) {
        if isRecording {
            finish()
        } else {
            Task { await start(onText: onText) }
        }
    }

    private func start(onText: @escaping (String) -> Void) async {
        errorMessage = nil
        guard await Self.requestSpeechAccess(), await AVAudioApplication.requestRecordPermission() else {
            errorMessage = "Allow the microphone and speech recognition in Settings to dictate."
            return
        }
        guard let recognizer, recognizer.isAvailable else {
            errorMessage = "Speech recognition is not available right now."
            return
        }
        cancel()
        do {
            let audio = AVAudioSession.sharedInstance()
            try audio.setCategory(.record, mode: .measurement, options: .duckOthers)
            try audio.setActive(true, options: .notifyOthersOnDeactivation)

            let request = SFSpeechAudioBufferRecognitionRequest()
            request.shouldReportPartialResults = true
            request.requiresOnDeviceRecognition = recognizer.supportsOnDeviceRecognition
            Self.installTap(on: engine.inputNode, feeding: request)
            engine.prepare()
            try engine.start()
            self.request = request
            isRecording = true

            task = recognizer.recognitionTask(with: request) { [weak self] result, error in
                let text = result?.bestTranscription.formattedString
                let isDone = error != nil || result?.isFinal == true
                Task { @MainActor in
                    guard let self, self.request === request else { return }
                    if let text, !text.isEmpty { onText(text) }
                    if isDone { self.cancel() }
                }
            }
        } catch {
            errorMessage = error.localizedDescription
            cancel()
        }
    }

    /// Stops listening but lets the last words come through.
    func finish() {
        stopAudio()
        request?.endAudio()
        isRecording = false
    }

    func cancel() {
        stopAudio()
        task?.cancel()
        task = nil
        request = nil
        isRecording = false
    }

    private func stopAudio() {
        guard isRecording || engine.isRunning else { return }
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    // Both callbacks arrive on background queues, so they are formed outside the main actor.

    private nonisolated static func requestSpeechAccess() async -> Bool {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { continuation.resume(returning: $0 == .authorized) }
        }
    }

    private nonisolated static func installTap(on node: AVAudioInputNode,
                                               feeding request: SFSpeechAudioBufferRecognitionRequest) {
        node.removeTap(onBus: 0)
        node.installTap(onBus: 0, bufferSize: 1024, format: node.outputFormat(forBus: 0)) { buffer, _ in
            request.append(buffer)
        }
    }
}
