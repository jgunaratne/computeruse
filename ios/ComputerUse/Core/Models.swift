import Foundation

// Wire types mirrored from computeruse/telemetry/events.py and computeruse/server/schemas.py.
// Only the fields the app uses are declared. ComputerUseTests decodes responses captured from a real server.

enum SessionStatus: String, Codable, Sendable {
    case created, starting, running, paused
    case awaitingApproval = "awaiting_approval"
    case completed, failed, cancelled
    case unknown

    init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self = SessionStatus(rawValue: raw) ?? .unknown
    }

    var label: String {
        switch self {
        case .created, .starting: return "Starting"
        case .running: return "Running"
        case .paused: return "Paused"
        case .awaitingApproval: return "Needs approval"
        case .completed: return "Completed"
        case .failed: return "Failed"
        case .cancelled: return "Cancelled"
        case .unknown: return "Unknown"
        }
    }

    /// The agent is parked at a checkpoint, so the server accepts operator input.
    var isParked: Bool { self == .paused || self == .awaitingApproval }
}

struct Session: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let task: String
    let backend: String
    let model: String
    let status: SessionStatus
    let outcome: String?
    let outcomeReason: String?
    let createdAt: Double
    let steps: Int
    let costUSD: Double?
    let displayWidth: Int?
    let displayHeight: Int?
    let metadata: [String: JSONValue]
    let terminal: Bool

    enum CodingKeys: String, CodingKey {
        case id, task, backend, model, status, outcome, steps, metadata, terminal
        case outcomeReason = "outcome_reason"
        case createdAt = "created_at"
        case costUSD = "cost_usd"
        case displayWidth = "display_width"
        case displayHeight = "display_height"
    }

    var operatorHasControl: Bool { metadata["operator_control"]?["active"]?.bool ?? false }
    var isMac: Bool { backend.hasPrefix("mac:") }
    var isPhone: Bool { backend.hasPrefix("android:") }
    var isTerminal: Bool { backend.hasPrefix("terminal:") }
    var maxSteps: Int? { metadata["budget"]?["max_steps"]?.int }
    var finalText: String? { metadata["final_text"]?.string }
    var created: Date { Date(timeIntervalSince1970: createdAt) }
}

struct SessionEvent: Codable, Equatable, Sendable {
    let seq: Int
    let ts: Double
    let type: String
    let data: [String: JSONValue]
}

/// Anything the server sends on `/api/sessions/{id}/ws` or `/api/events/ws`.
struct SocketMessage: Decodable, Sendable {
    let type: String
    let session: Session?
    let events: [SessionEvent]?
    let event: SessionEvent?
    let ok: Bool?
    let error: String?
}

struct Backend: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let label: String
    let available: Bool
    let reason: String?
    let isolated: Bool

    /// Set up in machines.toml, so its name is worth showing even while it is unreachable.
    var isMachine: Bool { id.contains(":") }
}

struct ChatNote: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let text: String
    let by: String
}

/// A conversation about one computer. Every message the agent acts on is a session.
struct Chat: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let title: String
    let backend: String
    let model: String
    let updatedAt: Double
    let memory: [ChatNote]
    let status: SessionStatus?
    /// Missing in the list of chats.
    let sessions: [Session]?

    enum CodingKeys: String, CodingKey {
        case id, title, backend, model, memory, status, sessions
        case updatedAt = "updated_at"
    }

    var updated: Date { Date(timeIntervalSince1970: updatedAt) }
}

struct SentMessage: Decodable, Sendable {
    let chat: Chat
    enum CodingKeys: String, CodingKey { case chat = "thread" }
}

struct ModelInfo: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let label: String
    let provider: String
    let available: Bool
}

struct ServerConfig: Codable, Sendable {
    struct Defaults: Codable, Sendable {
        let maxSteps: Int
        enum CodingKeys: String, CodingKey { case maxSteps = "max_steps" }
    }

    let model: String
    let models: [ModelInfo]
    let defaults: Defaults
}

struct DemoTask: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let backend: String
    let instruction: String
}

struct Schedule: Codable, Identifiable, Equatable, Sendable {
    struct Run: Codable, Equatable, Sendable {
        let status: String
        let summary: String
        let error: String?
        let sessionID: String?
        enum CodingKeys: String, CodingKey {
            case status, summary, error
            case sessionID = "session_id"
        }
    }

    let id: String
    let title: String
    let plan: String
    let status: String
    let nextRunAt: Double?
    let lastRun: Run?
    let triggerSummary: String

    enum CodingKeys: String, CodingKey {
        case id, title, plan, status
        case nextRunAt = "next_run_at"
        case lastRun = "last_run"
        case triggerSummary = "trigger_summary"
    }

    var isActive: Bool { status == "active" }
}

// MARK: - Requests

struct NewSessionRequest: Encodable {
    struct Overrides: Encodable {
        var maxSteps: Int?
        enum CodingKeys: String, CodingKey { case maxSteps = "max_steps" }
    }

    struct Guardrails: Encodable {
        var allowedDomains: [String]
        enum CodingKeys: String, CodingKey { case allowedDomains = "allowed_domains" }
    }

    var task: String
    var backend: String
    var model: String
    var demoTask: String?
    var overrides = Overrides()
    var guardrails: Guardrails?
    var startPaused = false

    enum CodingKeys: String, CodingKey {
        case task, backend, model, overrides, guardrails
        case demoTask = "demo_task"
        case startPaused = "start_paused"
    }
}

struct ChatChange: Encodable {
    var title: String?
    var backend: String?
    var model: String?
}

struct ControlRequest: Encodable {
    enum Command: String, Encodable {
        case pause, resume, step, cancel, approve, reject, instruct, budget
        case takeControl = "take_control"
        case releaseControl = "release_control"
    }

    var command: Command
    var approvalID: String?
    var text: String?
    var resume: Bool?
    var maxSteps: Int?

    enum CodingKeys: String, CodingKey {
        case command, text, resume
        case approvalID = "approval_id"
        case maxSteps = "max_steps"
    }
}

struct NewScheduleRequest: Encodable {
    struct Trigger: Encodable {
        var frequency: String
        var timeOfDay: String
        enum CodingKeys: String, CodingKey {
            case frequency
            case timeOfDay = "time_of_day"
        }
    }

    var title: String
    var plan: String
    var targetKind = "session"
    var backend: String
    var model: String
    var trigger: Trigger

    enum CodingKeys: String, CodingKey {
        case title, plan, backend, model, trigger
        case targetKind = "target_kind"
    }
}

/// One operator input, in the vocabulary of computeruse/computer/actions.py (which rejects unknown fields).
struct InputAction: Encodable, Equatable {
    var action: String
    var coordinate: [Int]?
    var text: String?
    var scrollDirection: String?
    var scrollAmount: Int?

    enum CodingKeys: String, CodingKey {
        case action, coordinate, text
        case scrollDirection = "scroll_direction"
        case scrollAmount = "scroll_amount"
    }

    static func pointer(_ action: String, at point: ScreenPoint) -> InputAction {
        InputAction(action: action, coordinate: [point.x, point.y])
    }

    static func key(_ chord: String) -> InputAction { InputAction(action: "key", text: chord) }
    static func type(_ text: String) -> InputAction { InputAction(action: "type", text: text) }
}

struct InputMessage: Encodable {
    let type = "input"
    let action: InputAction

    enum CodingKeys: String, CodingKey { case type, action }
}
