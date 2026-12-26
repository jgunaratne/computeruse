import Foundation

struct PendingApproval: Equatable, Identifiable {
    let id: String
    let summary: String
    /// What a `type` action would type, in full. The server's own label cuts it at 40 characters.
    let textToType: String?
    /// The action has a position, which the screen marks.
    let hasTarget: Bool
    let reason: String
}

struct TimelineEntry: Identifiable, Equatable {
    enum Kind: Equatable {
        /// What the agent said.
        case thought
        /// What it reasoned before acting.
        case thinking
        case step(StepState)
        case note
        case warning
        case problem
        case person
    }

    enum StepState: Equatable { case pending, succeeded, failed, blocked }

    let id: Int
    let time: Date
    var kind: Kind
    var title: String
    var detail: String?
    var frameSeq: Int?
    var points: [ScreenPoint] = []
}

/// Folds the event log into what the app shows. The iOS counterpart of web/src/lib/timeline.ts,
/// but incremental: events are applied one at a time as they arrive.
struct Timeline {
    private(set) var entries: [TimelineEntry] = []
    private(set) var approval: PendingApproval?
    private(set) var maxSteps: Int?
    private(set) var lastFrameSeq: Int?
    private(set) var lastEventSeq = -1
    /// Where the most recent action landed, for the marker on the live screen.
    private(set) var lastPoints: [ScreenPoint] = []
    private var stepIndex: [Int: Int] = [:]

    init(events: [SessionEvent] = []) {
        for event in events { apply(event) }
    }

    mutating func apply(_ event: SessionEvent) {
        guard event.seq > lastEventSeq else { return }
        lastEventSeq = event.seq
        let data = event.data

        switch event.type {
        case "session.started":
            maxSteps = data["config"]?["max_steps"]?.int
        case "frame":
            lastFrameSeq = data["seq"]?.int
        case "assistant.text":
            let text = (data["text"]?.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { add(event, .thought, text) }
        case "assistant.thinking":
            let thinking = Copy.thinking(data["text"]?.string ?? "")
            if !thinking.title.isEmpty { add(event, .thinking, thinking.title, thinking.detail) }
        case "memory.saved":
            add(event, .note, "Saved to this chat's memory", data["text"]?.string)
        case "action.proposed":
            guard let step = data["step"]?.int else { return }
            let points = Self.points(data["coordinates"])
            lastPoints = points
            add(event, .step(.pending), Self.label(data), frameSeq: lastFrameSeq, points: points)
            stepIndex[step] = entries.count - 1
        case "guardrail.decision":
            guard let index = stepIndex[data["step"]?.int ?? -1], data["decision"]?.string != "allow" else { return }
            entries[index].detail = data["reason"]?.string
        case "approval.requested":
            guard let id = data["approval_id"]?.string else { return }
            let types = data["kind"]?.string == "type"
            approval = PendingApproval(id: id, summary: Self.label(data),
                                       textToType: types ? data["action"]?["text"]?.string : nil,
                                       hasTarget: data["action"]?["coordinate"]?.array != nil,
                                       reason: data["reason"]?.string ?? "")
        case "approval.resolved":
            approval = nil
        case "action.executed":
            finishStep(event)
        case "stuck.nudged":
            add(event, .warning, "That had no effect. Asking the agent to try another way.")
        case "session.paused":
            add(event, .note, "Paused")
        case "session.resumed":
            add(event, .note, "Resumed")
        case "user.instruction":
            add(event, .person, "You: \(data["text"]?.string ?? "")")
        case "manual.action":
            add(event, .person, "You: \(data["description"]?.string ?? "input")", data["error"]?.string)
        case "operator.control":
            if data["state"]?.string == "taken" {
                add(event, .person, "You took control")
            } else {
                add(event, .person, "You handed back control", data["summary"]?.string)
            }
        case "budget.changed":
            if let steps = data["budget"]?["max_steps"]?.int {
                maxSteps = steps
                add(event, .person, "You set the step limit to \(steps)")
            }
        case "model.retry":
            add(event, .warning, "The model didn't answer. Trying again.", data["error"]?.string)
        case "error":
            add(event, .problem, "Something went wrong", data["message"]?.string ?? data["detail"]?.string)
        case "session.ended":
            approval = nil
        default:
            break
        }
    }

    private mutating func finishStep(_ event: SessionEvent) {
        let data = event.data
        let state: TimelineEntry.StepState
        if data["blocked"]?.bool == true || data["rejected"]?.bool == true {
            state = .blocked
        } else {
            state = data["ok"]?.bool == true ? .succeeded : .failed
        }
        guard let index = stepIndex[data["step"]?.int ?? -1] else {
            // The server reports unparseable actions as executed without a proposal.
            add(event, .step(state), data["description"]?.string ?? "action", data["error"]?.string)
            return
        }
        entries[index].kind = .step(state)
        if let error = data["error"]?.string { entries[index].detail = error }
    }

    private mutating func add(_ event: SessionEvent, _ kind: TimelineEntry.Kind, _ title: String,
                              _ detail: String? = nil, frameSeq: Int? = nil, points: [ScreenPoint] = []) {
        entries.append(TimelineEntry(id: event.seq, time: Date(timeIntervalSince1970: event.ts), kind: kind,
                                     title: title, detail: detail, frameSeq: frameSeq, points: points))
    }

    private static func label(_ data: [String: JSONValue]) -> String {
        Copy.action(kind: data["kind"]?.string, action: data["action"], fallback: data["description"]?.string ?? "Action")
    }

    private static func points(_ value: JSONValue?) -> [ScreenPoint] {
        (value?.array ?? []).compactMap { pair in
            guard let xy = pair.array, xy.count == 2, let x = xy[0].int, let y = xy[1].int else { return nil }
            return ScreenPoint(x: x, y: y)
        }
    }
}
