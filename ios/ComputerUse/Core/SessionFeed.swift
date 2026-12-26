import Foundation
import Observation

/// The session list, kept live by the server's all-sessions socket.
@MainActor
@Observable
final class SessionFeed {
    let api: APIClient
    private(set) var sessions: [Session] = []
    private(set) var isConnected = false
    private(set) var hasLoaded = false
    private(set) var errorMessage: String?

    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var socket: URLSessionWebSocketTask?

    init(api: APIClient) {
        self.api = api
    }

    var needingApproval: [Session] { sessions.filter { $0.status == .awaitingApproval } }

    func start() {
        guard task == nil else { return }
        task = Task { await run() }
    }

    func stop() {
        task?.cancel()
        task = nil
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        isConnected = false
    }

    func refresh() async {
        do {
            sessions = try await api.sessions()
            hasLoaded = true
            errorMessage = nil
        } catch is CancellationError {
            return
        } catch {
            if !Task.isCancelled { errorMessage = error.localizedDescription }
        }
    }

    func insert(_ session: Session) {
        if let index = sessions.firstIndex(where: { $0.id == session.id }) {
            sessions[index] = session
        } else {
            sessions.insert(session, at: 0)
            sessions.sort { $0.createdAt > $1.createdAt }
        }
    }

    private func run() async {
        var attempt = 0
        while !Task.isCancelled {
            let socket = api.webSocket("/api/events/ws")
            self.socket = socket
            socket.resume()
            // Load the list after opening the socket, so a change in between is not missed for long.
            await refresh()
            do {
                while !Task.isCancelled {
                    let message = try await SocketMessage.receive(from: socket)
                    attempt = 0
                    isConnected = true
                    if let session = message.session { insert(session) }
                }
            } catch {
                // Reconnect below.
            }
            socket.cancel(with: .goingAway, reason: nil)
            if Task.isCancelled { return }
            isConnected = false
            attempt += 1
            try? await Task.sleep(for: .seconds(Backoff.delay(attempt)))
        }
    }
}

enum Backoff {
    static func delay(_ attempt: Int) -> Double { min(10, 0.5 * pow(2, Double(min(attempt, 6)))) }
}

extension SocketMessage {
    /// Decoding happens off the main actor: preview frames arrive up to 30 times a second.
    nonisolated static func receive(from socket: URLSessionWebSocketTask) async throws -> SocketMessage {
        let data: Data
        switch try await socket.receive() {
        case .string(let text): data = Data(text.utf8)
        case .data(let bytes): data = bytes
        @unknown default: throw URLError(.cannotParseResponse)
        }
        return try JSONDecoder().decode(SocketMessage.self, from: data)
    }
}
