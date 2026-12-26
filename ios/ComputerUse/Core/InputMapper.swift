import CoreGraphics
import Foundation

struct ScreenPoint: Equatable {
    var x: Int
    var y: Int
}

/// Touch and keyboard to computer actions. The iOS counterpart of web/src/lib/input.ts.
enum InputMapper {
    /// Position inside the (unzoomed) image view to display pixels, clamped to the display.
    static func displayPoint(_ point: CGPoint, in view: CGSize, display: CGSize) -> ScreenPoint {
        let x = (point.x / max(1, view.width) * display.width).rounded()
        let y = (point.y / max(1, view.height) * display.height).rounded()
        return ScreenPoint(
            x: Int(min(max(0, x), max(0, display.width - 1))),
            y: Int(min(max(0, y), max(0, display.height - 1)))
        )
    }

    /// xdotool names for characters that cannot appear literally inside a chord.
    private static let chordNames: [Character: String] = [
        "+": "plus", "-": "minus", "=": "equal", ",": "comma", ".": "period", "/": "slash",
        "\\": "backslash", ";": "semicolon", "'": "apostrophe", "`": "grave",
        "[": "bracketleft", "]": "bracketright", " ": "space", "\n": "Return", "\t": "Tab",
    ]

    /// Keyboard text to actions. Armed modifiers turn a single character into a chord.
    static func actions(forText text: String, modifiers: Set<Modifier>) -> [InputAction] {
        if !modifiers.isEmpty, text.count == 1, let character = text.first {
            var active = modifiers
            var key = chordNames[character] ?? String(character)
            if character.isUppercase {
                key = character.lowercased()
                active.insert(.shift)
            }
            return [.key(chord(key, modifiers: active))]
        }
        // Newlines and tabs are key presses; everything between them is typed literally.
        var result: [InputAction] = []
        var pending = ""
        func flush() {
            if !pending.isEmpty { result.append(.type(pending)) }
            pending = ""
        }
        for character in text {
            switch character {
            case "\n", "\r\n", "\r":
                flush()
                result.append(.key("Return"))
            case "\t":
                flush()
                result.append(.key("Tab"))
            default:
                pending.append(character)
            }
        }
        flush()
        return result
    }

    static func chord(_ key: String, modifiers: Set<Modifier>) -> String {
        (Modifier.allCases.filter(modifiers.contains).map(\.rawValue) + [key]).joined(separator: "+")
    }

    /// Username, Tab, password, and optionally Return.
    static func signIn(username: String, password: String, submit: Bool) -> [InputAction] {
        var result: [InputAction] = [.type(username), .key("Tab"), .type(password)]
        if submit { result.append(.key("Return")) }
        return result
    }
}

/// Raw values are xdotool modifier names, declared in the order chords are written.
enum Modifier: String, CaseIterable, Identifiable {
    case ctrl, alt, shift
    case superKey = "super"

    var id: String { rawValue }

    /// Key caps as they are printed on the computer's own keyboard.
    func label(isMac: Bool) -> String {
        guard isMac else { return self == .superKey ? "Super" : rawValue.capitalized }
        switch self {
        case .ctrl: return "⌃ Ctrl"
        case .alt: return "⌥ Option"
        case .shift: return "⇧ Shift"
        case .superKey: return "⌘ Cmd"
        }
    }

    /// The most used modifier comes first.
    static func ordered(isMac: Bool) -> [Modifier] { isMac ? [.superKey, .shift, .alt, .ctrl] : allCases }
}

/// Turns finger travel into whole wheel clicks. Direction follows the content, as everywhere on iOS.
struct ScrollAccumulator {
    private var x: CGFloat = 0
    private var y: CGFloat = 0
    private let pointsPerClick: CGFloat = 22

    mutating func reset() {
        x = 0
        y = 0
    }

    mutating func push(dx: CGFloat, dy: CGFloat, at point: ScreenPoint) -> [InputAction] {
        x += dx
        y += dy
        var result: [InputAction] = []
        let clicksY = Int(y / pointsPerClick)
        if clicksY != 0 {
            y -= CGFloat(clicksY) * pointsPerClick
            result.append(scroll(clicksY > 0 ? "up" : "down", abs(clicksY), point))
        }
        let clicksX = Int(x / pointsPerClick)
        if clicksX != 0 {
            x -= CGFloat(clicksX) * pointsPerClick
            result.append(scroll(clicksX > 0 ? "left" : "right", abs(clicksX), point))
        }
        return result
    }

    private func scroll(_ direction: String, _ amount: Int, _ point: ScreenPoint) -> InputAction {
        InputAction(action: "scroll", coordinate: [point.x, point.y],
                    scrollDirection: direction, scrollAmount: min(10, amount))
    }
}
