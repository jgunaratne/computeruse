import SwiftUI

extension SessionStatus {
    var color: Color {
        switch self {
        case .running, .starting, .created: return .blue
        case .awaitingApproval: return .orange
        case .completed: return .green
        case .failed: return .red
        case .paused, .cancelled, .unknown: return .secondary
        }
    }

    var symbol: String {
        switch self {
        case .created, .starting: return "hourglass"
        case .running: return "play.circle.fill"
        case .paused: return "pause.circle.fill"
        case .awaitingApproval: return "hand.raised.fill"
        case .completed: return "checkmark.circle.fill"
        case .failed: return "xmark.octagon.fill"
        case .cancelled: return "stop.circle.fill"
        case .unknown: return "questionmark.circle"
        }
    }
}

struct StatusLabel: View {
    let status: SessionStatus
    let text: String

    var body: some View {
        Label(text, systemImage: status.symbol)
            .font(.caption.weight(.medium))
            .foregroundStyle(status.color)
    }
}

/// The one main action of a screen, always visible at the bottom.
struct BottomAction: View {
    let title: String
    let symbol: String
    var isBusy = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Group {
                if isBusy { ProgressView() } else { Label(title, systemImage: symbol) }
            }
            .font(.headline)
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(.borderedProminent)
        .controlSize(.large)
        .disabled(isBusy)
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background(.bar)
    }
}

/// Which server is in use, and the way to switch.
struct ServerButton: View {
    let name: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            // A toolbar shows a plain Label as an icon only, and the name is the point.
            HStack(spacing: 5) {
                Image(systemName: "server.rack")
                Text(name).lineLimit(1)
            }
            .font(.subheadline)
        }
        .accessibilityLabel("Server: \(name)")
        .accessibilityHint("Switch or add servers")
    }
}

/// A list that could not load, which is different from an empty one.
struct LoadFailedView: View {
    let title: String
    let message: String
    let retry: () async -> Void

    var body: some View {
        ContentUnavailableView {
            Label(title, systemImage: "wifi.exclamationmark")
        } description: {
            Text(message)
        } actions: {
            Button("Try again") { Task { await retry() } }.buttonStyle(.borderedProminent)
        }
    }
}

/// A text field that grows, with a microphone and a send button.
struct Composer: View {
    let prompt: String
    @Binding var text: String
    let send: () -> Void

    @StateObject private var dictation = Dictation()

    private var trimmed: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let message = dictation.errorMessage {
                Text(message).font(.caption).foregroundStyle(.red)
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField(prompt, text: $text, axis: .vertical)
                    .lineLimit(1...4)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 9)
                    .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 18))
                DictationButton(dictation: dictation, text: $text)
                    .frame(width: 36, height: 38)
                Button {
                    dictation.cancel()
                    send()
                } label: {
                    Image(systemName: "arrow.up.circle.fill").font(.title)
                }
                .disabled(trimmed.isEmpty)
                .accessibilityLabel("Send")
            }
        }
        .onDisappear { dictation.cancel() }
    }
}

/// Appends dictated words to whatever is already in `text`.
struct DictationButton: View {
    @ObservedObject var dictation: Dictation
    @Binding var text: String

    var body: some View {
        Button {
            let prefix = text.isEmpty || text.hasSuffix(" ") ? text : text + " "
            dictation.toggle { text = prefix + $0 }
        } label: {
            Image(systemName: dictation.isRecording ? "stop.circle.fill" : "mic")
                .font(.title3)
                .foregroundStyle(dictation.isRecording ? Color.red : Color.accentColor)
        }
        .buttonStyle(.borderless)
        .accessibilityLabel(dictation.isRecording ? "Stop dictating" : "Dictate")
    }
}

extension Text {
    /// Bold, code and links in what a model wrote. Line breaks stay as they are.
    init(markdown: String) {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        self.init((try? AttributedString(markdown: markdown, options: options)) ?? AttributedString(markdown))
    }
}

extension View {
    /// Shows `message` as an alert and clears it when dismissed.
    func errorAlert(_ message: Binding<String?>) -> some View {
        alert("That didn't work", isPresented: Binding(
            get: { message.wrappedValue != nil },
            set: { if !$0 { message.wrappedValue = nil } }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(message.wrappedValue ?? "")
        }
    }
}
