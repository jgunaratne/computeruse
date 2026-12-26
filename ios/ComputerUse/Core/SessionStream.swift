import Foundation
import Observation
import UIKit

/// One session, live: history on connect, then events and preview frames, with operator input going the other way.
@MainActor
@Observable
final class SessionStream {
    let id: String
    let api: APIClient
    private(set) var session: Session?
    private(set) var timeline = Timeline()
    private(set) var screen: UIImage?
    private(set) var isConnected = false
    private(set) var hasEnded = false
    var errorMessage: String?
    /// The iOS keyboard is open and types on the computer.
    var isTyping = false

    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var socket: URLSessionWebSocketTask?
    @ObservationIgnored private var hasPreview = false

    init(id: String, session: Session?, api: APIClient) {
        self.id = id
        self.session = session
        self.api = api
    }

    // MARK: Lifecycle

    func start() {
        guard task == nil, !hasEnded else { return }
        task = Task { await run() }
    }

    func stop() {
        task?.cancel()
        task = nil
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        isConnected = false
    }

    private func run() async {
        var attempt = 0
        while !Task.isCancelled && !hasEnded {
            let socket = api.webSocket("/api/sessions/\(id)/ws")
            self.socket = socket
            hasPreview = false
            socket.resume()
            do {
                while !Task.isCancelled && !hasEnded {
                    let message = try await SocketMessage.receive(from: socket)
                    attempt = 0
                    isConnected = true
                    await handle(message)
                }
            } catch {
                // Reconnect below.
            }
            socket.cancel(with: .goingAway, reason: nil)
            if Task.isCancelled { return }
            isConnected = false
            if hasEnded { return }
            // A socket failure says little. Ask over HTTP, which gives a readable reason.
            do {
                session = try await api.session(id)
            } catch APIError.unreachable {
                // Keep trying quietly, the screen shows "Reconnecting".
            } catch let error as APIError {
                errorMessage = error.localizedDescription
                if error == .unauthorized { return }
                if case .http(404, _) = error { return }
            } catch {
                // Cancelled: the loop condition ends it.
            }
            attempt += 1
            try? await Task.sleep(for: .seconds(Backoff.delay(attempt)))
        }
    }

    private func handle(_ message: SocketMessage) async {
        if let session = message.session { self.session = session }
        switch message.type {
        case "history":
            timeline = Timeline(events: message.events ?? [])
            // While the user drives, no frames are saved: what is on screen is newer than the last one.
            if screen == nil || !hasControl { await showLatestFrame() }
        case "event":
            guard let event = message.event else { return }
            if event.type == "preview" {
                if let image = await Self.decodePreview(event) {
                    screen = image
                    hasPreview = true
                }
            } else {
                timeline.apply(event)
                if event.type == "frame", !hasPreview { await showLatestFrame() }
            }
        case "end":
            await showLatestFrame()
            hasEnded = true
        case "input_result":
            if message.ok == false { errorMessage = message.error ?? "The computer rejected that input." }
        default:
            break
        }
    }

    private nonisolated static func decodePreview(_ event: SessionEvent) async -> UIImage? {
        guard let text = event.data["jpeg_b64"]?.string, let data = Data(base64Encoded: text) else { return nil }
        return UIImage(data: data)?.preparingForDisplay()
    }

    /// The server only sends a preview when the screen changes, so a still screen needs the last saved frame.
    private func showLatestFrame() async {
        guard let seq = timeline.lastFrameSeq, let data = try? await api.frame(session: id, seq: seq),
              let image = UIImage(data: data) else { return }
        screen = image
    }

    // MARK: State

    var displaySize: CGSize {
        if let width = session?.displayWidth, let height = session?.displayHeight, width > 0, height > 0 {
            return CGSize(width: width, height: height)
        }
        return CGSize(width: 1280, height: 800)
    }

    var hasControl: Bool { !isOver && (session?.operatorHasControl ?? false) }
    /// The server accepts input only once the agent has finished its current step.
    var canSendInput: Bool { hasControl && isConnected && (session?.status.isParked ?? false) }
    var isOver: Bool { hasEnded || (session?.terminal ?? false) }
    var maxSteps: Int? { timeline.maxSteps ?? session?.maxSteps }

    var isTerminal: Bool { session?.isTerminal ?? false }

    // MARK: Commands

    /// Returns whether the server accepted the command. Failures are reported through `errorMessage`.
    @discardableResult
    func control(_ request: ControlRequest) async -> Bool {
        do {
            try await api.control(id, request)
            return true
        } catch {
            errorMessage = error.localizedDescription
            return false
        }
    }

    /// Touches on the screen. A terminal has no pointer, so there a tap opens the keyboard.
    func touch(_ actions: [InputAction]) {
        guard isTerminal else { return send(actions) }
        send(actions.filter { $0.action == "scroll" })
        if actions.contains(where: { $0.action == "left_click" }) { isTyping = true }
    }

    func send(_ actions: [InputAction]) {
        guard canSendInput, let socket else {
            if hasControl && !isConnected { errorMessage = "The connection dropped, so that didn't reach the computer. Try again in a moment." }
            return
        }
        for action in actions {
            guard let data = try? JSONEncoder().encode(InputMessage(action: action)) else { continue }
            // The completion-handler form keeps inputs in order; separate tasks would not.
            socket.send(.string(String(decoding: data, as: UTF8.self))) { [weak self] error in
                guard error != nil else { return }
                Task { @MainActor in self?.errorMessage = "The connection dropped, so that didn't reach the computer. Try again in a moment." }
            }
        }
    }
}
