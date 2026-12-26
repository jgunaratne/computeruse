import Foundation

enum APIError: LocalizedError, Equatable {
    case unauthorized
    case redirected
    case notAComputeruseServer
    case unreachable(String)
    case mismatch
    case http(Int, String)

    var errorDescription: String? {
        switch self {
        case .unauthorized:
            return "The server did not accept this iPhone's access token. Run \"computeruse pair\" on the server and add it again."
        case .redirected:
            return "The server answered with a redirect, usually a sign-in page in front of it. The app needs a direct address."
        case .notAComputeruseServer:
            return "Something answered at that address, but it is not a computeruse server."
        case .unreachable(let name):
            return "Can't reach \(name). Check that the server is running and that this iPhone is on the same network or tailnet."
        case .mismatch:
            return "The app and the server don't understand each other. Update both to the same version."
        case .http(let status, let detail):
            return detail.isEmpty ? "The server answered with status \(status)." : detail
        }
    }
}

/// Never follow redirects: the bearer token must not travel to a host the user did not choose.
private final class RefuseRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct APIClient: Sendable {
    let server: ServerProfile

    private static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.waitsForConnectivity = false
        config.timeoutIntervalForRequest = 60  // the server's socket heartbeat arrives every 20 to 25 s
        return URLSession(configuration: config, delegate: RefuseRedirects(), delegateQueue: nil)
    }()

    // MARK: Transport

    private func request(_ url: URL, timeout: TimeInterval) -> URLRequest {
        var request = URLRequest(url: url, timeoutInterval: timeout)
        if !server.token.isEmpty {
            request.setValue("Bearer \(server.token)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    private func data(for request: URLRequest) async throws -> Data {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await Self.session.data(for: request)
        } catch let error as URLError {
            if error.code == .cancelled { throw CancellationError() }
            throw APIError.unreachable(server.name)
        }
        guard let http = response as? HTTPURLResponse else { throw APIError.notAComputeruseServer }
        switch http.statusCode {
        case 200..<300: return data
        case 300..<400: throw APIError.redirected
        case 401: throw APIError.unauthorized
        default:
            let body = try? JSONDecoder().decode(JSONValue.self, from: data)
            // agentd, when the server is behind one, answers with its own kind of error.
            throw APIError.http(http.statusCode, body?["detail"]?.string ?? body?["error"]?["message"]?.string ?? "")
        }
    }

    private func get<T: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> T {
        let data = try await self.data(for: request(server.url(path, query: query), timeout: 20))
        return try decode(data)
    }

    private func decode<T: Decodable>(_ data: Data) throws -> T {
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            throw APIError.mismatch
        }
    }

    @discardableResult
    private func send(_ method: String, _ path: String, body: (any Encodable)? = nil,
                      query: [URLQueryItem] = []) async throws -> Data {
        var request = self.request(server.url(path, query: query), timeout: 30)
        request.httpMethod = method
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(body)
        }
        return try await data(for: request)
    }

    func webSocket(_ path: String) -> URLSessionWebSocketTask {
        let task = Self.session.webSocketTask(with: request(server.url(path, webSocket: true), timeout: 60))
        task.maximumMessageSize = 64 * 1024 * 1024  // `history` carries every model turn; the default is 1 MB
        return task
    }

    // MARK: Endpoints

    func check() async throws {
        let health: JSONValue
        do {
            health = try await get("/api/health")
        } catch APIError.mismatch {
            throw APIError.notAComputeruseServer
        }
        guard health["ok"]?.bool == true else { throw APIError.notAComputeruseServer }
    }

    func config() async throws -> ServerConfig { try await get("/api/config") }
    func backends() async throws -> [Backend] { try await get("/api/backends") }
    func demoTasks() async throws -> [DemoTask] { try await get("/api/demo-tasks") }

    func sessions() async throws -> [Session] {
        try await get("/api/sessions", query: [URLQueryItem(name: "limit", value: "100")])
    }

    func session(_ id: String) async throws -> Session { try await get("/api/sessions/\(id)") }

    func createSession(_ body: NewSessionRequest) async throws -> Session {
        let data = try await send("POST", "/api/sessions", body: body)
        return try decode(data)
    }

    func control(_ id: String, _ body: ControlRequest) async throws {
        try await send("POST", "/api/sessions/\(id)/control", body: body)
    }

    func frame(session id: String, seq: Int) async throws -> Data {
        try await data(for: request(server.url("/api/sessions/\(id)/frames/\(seq).png"), timeout: 20))
    }

    func chats() async throws -> [Chat] { try await get("/api/threads") }
    func chat(_ id: String) async throws -> Chat { try await get("/api/threads/\(id)") }

    func createChat(backend: String, model: String) async throws -> Chat {
        let data = try await send("POST", "/api/threads", body: ["backend": backend, "model": model] as [String: String])
        return try decode(data)
    }

    /// Starts a task, or steers the one that is running.
    func sendMessage(_ text: String, chat id: String) async throws -> Chat {
        let data = try await send("POST", "/api/threads/\(id)/messages", body: ["text": text] as [String: String])
        let sent: SentMessage = try decode(data)
        return sent.chat
    }

    func updateChat(_ id: String, _ change: ChatChange) async throws {
        try await send("PATCH", "/api/threads/\(id)", body: change)
    }

    func deleteChat(_ id: String) async throws { try await send("DELETE", "/api/threads/\(id)") }

    func addNote(_ text: String, chat id: String) async throws {
        try await send("POST", "/api/threads/\(id)/memory", body: ["text": text] as [String: String])
    }

    func deleteNote(_ noteID: String, chat id: String) async throws {
        try await send("DELETE", "/api/threads/\(id)/memory/\(noteID)")
    }

    func schedules() async throws -> [Schedule] { try await get("/api/schedules") }

    func createSchedule(_ body: NewScheduleRequest) async throws {
        try await send("POST", "/api/schedules", body: body)
    }

    func setSchedule(_ id: String, active: Bool) async throws {
        let body = active ? ["status": "active"] : ["status": "paused", "pause_reason": "user_action"]
        try await send("POST", "/api/schedules/\(id)/status", body: body)
    }

    func runSchedule(_ id: String) async throws {
        try await send("POST", "/api/schedules/\(id)/run", query: [URLQueryItem(name: "wait", value: "false")])
    }

    func deleteSchedule(_ id: String) async throws {
        try await send("DELETE", "/api/schedules/\(id)")
    }
}
