import Foundation

/// Turns the server's vocabulary (outcomes, actions, demo ids) into words for people.
enum Copy {
    struct Result: Equatable {
        let title: String
        let detail: String
        /// What the user can do about it, if anything.
        var advice: String?
    }

    static func result(outcome: String?, reason: String?, finalText: String?, steps: Int) -> Result {
        let raw = reason ?? ""
        switch outcome {
        case "completed":
            return Result(title: "Done", detail: finalText ?? "The agent finished without writing a summary.")
        case "max_steps":
            return Result(title: "Ran out of steps", detail: "It stopped after \(steps) steps, before finishing.",
                          advice: "Run it again with a higher step limit.")
        case "timeout":
            return Result(title: "Ran out of time", detail: "It reached the server's time limit before finishing.",
                          advice: "Try splitting it into smaller tasks.")
        case "budget_exceeded":
            return Result(title: "Reached the cost limit", detail: "It stopped to avoid spending more.",
                          advice: "Try a cheaper model or a smaller task.")
        case "stuck":
            return Result(title: "Got stuck", detail: "The same action kept having no effect on the screen.",
                          advice: "Run it again with more specific instructions.")
        case "guardrail_blocked":
            return Result(title: "Blocked by a safety rule", detail: raw,
                          advice: "Change the task, or the allowed sites, and run it again.")
        case "cancelled":
            return Result(title: "Stopped", detail: "This task was stopped before it finished.")
        case "model_error":
            return Result(title: "The model failed", detail: raw, advice: "Run it again, or choose another model.")
        case "computer_error":
            return Result(title: "The computer failed", detail: raw, advice: "Check the server, then run it again.")
        default:
            return Result(title: "Ended unexpectedly", detail: raw.isEmpty ? "The server gave no reason." : raw,
                          advice: "Run it again.")
        }
    }

    /// "left click at (368, 724)" says little on a phone; the screenshot behind the step shows where.
    static func action(kind: String?, action: JSONValue?, fallback: String) -> String {
        let text = action?["text"]?.string ?? ""
        switch kind {
        case "left_click": return "Click"
        case "right_click": return "Right-click"
        case "middle_click": return "Middle-click"
        case "double_click": return "Double-click"
        case "triple_click": return "Triple-click"
        case "mouse_move": return "Move the pointer"
        case "left_click_drag": return "Drag"
        case "left_mouse_down": return "Press the mouse button"
        case "left_mouse_up": return "Release the mouse button"
        case "type" where !text.isEmpty: return "Type “\(text)”"
        case "key" where !text.isEmpty: return "Press \(text)"
        case "hold_key" where !text.isEmpty: return "Hold \(text)"
        case "scroll": return "Scroll \(action?["scroll_direction"]?.string ?? "")".trimmingCharacters(in: .whitespaces)
        case "wait": return "Wait"
        case "screenshot", "zoom", "cursor_position": return "Look at the screen"
        default: return fallback
        }
    }

    /// Gemini starts a thought with a bold headline; the rest is the detail.
    static func thinking(_ text: String) -> (title: String, detail: String?) {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard text.hasPrefix("**"), let end = text.dropFirst(2).range(of: "**") else { return (text, nil) }
        let title = String(text[text.index(text.startIndex, offsetBy: 2)..<end.lowerBound])
        let detail = text[end.upperBound...].trimmingCharacters(in: .whitespacesAndNewlines)
        return (title, detail.isEmpty ? nil : detail)
    }

    /// "browser-smoke/wikipedia_article" becomes "Wikipedia article".
    static func demoTitle(_ id: String) -> String {
        let name = (id.split(separator: "/").last.map(String.init) ?? id).replacingOccurrences(of: "_", with: " ")
        return name.prefix(1).uppercased() + name.dropFirst()
    }
}

extension Session {
    var result: Copy.Result {
        Copy.result(outcome: outcome, reason: outcomeReason, finalText: finalText, steps: steps)
    }

    var statusText: String { terminal ? result.title : status.label }
}
