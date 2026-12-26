import SwiftUI
import UIKit

/// Everything under the screen while the user drives: keyboard, special keys, Quick Fill, handing back.
struct ControlDeck: View {
    @Bindable var stream: SessionStream
    let isBusy: Bool
    let run: (ControlRequest) -> Void

    @State private var modifiers: Set<Modifier> = []
    @State private var showsQuickFill = false
    @State private var showsCompose = false
    @State private var composed = ""
    @State private var showsHelp = false
    @AppStorage("hasSeenTouchHelp") private var hasSeenHelp = false

    private static let keys: [(label: String, key: String, name: String)] = [
        ("Esc", "Escape", "Escape"), ("Tab", "Tab", "Tab"), ("⏎", "Return", "Return"),
        ("←", "Left", "Left arrow"), ("↑", "Up", "Up arrow"), ("↓", "Down", "Down arrow"), ("→", "Right", "Right arrow"),
        ("PgUp", "Page_Up", "Page up"), ("PgDn", "Page_Down", "Page down"),
        ("Home", "Home", "Home"), ("End", "End", "End"), ("Del", "Delete", "Forward delete"),
    ]

    private static let shortcuts: [(label: String, chord: String)] = [
        ("Address bar", "ctrl+l"), ("New tab", "ctrl+t"), ("Close tab", "ctrl+w"), ("Reload", "ctrl+r"), ("Back", "alt+Left"),
        ("Find", "ctrl+f"), ("Select all", "ctrl+a"), ("Copy", "ctrl+c"), ("Paste the computer's clipboard", "ctrl+v"), ("Undo", "ctrl+z"),
    ]

    private static let macShortcuts: [(label: String, chord: String)] = [
        ("Spotlight", "super+space"), ("Address bar", "super+l"), ("New tab", "super+t"), ("Close tab", "super+w"),
        ("Reload", "super+r"), ("Back", "super+bracketleft"), ("Find", "super+f"), ("Select all", "super+a"),
        ("Copy", "super+c"), ("Paste the computer's clipboard", "super+v"), ("Undo", "super+z"), ("Switch app", "super+Tab"),
    ]

    private static let terminalShortcuts: [(label: String, chord: String)] = [
        ("Stop the command", "ctrl+c"), ("Clear the screen", "ctrl+l"), ("Search earlier commands", "ctrl+r"),
        ("Start of the line", "ctrl+a"), ("End of the line", "ctrl+e"), ("Delete the line", "ctrl+u"),
    ]

    private static let phoneKeys: [(label: String, key: String, name: String)] = [
        ("Back", "Back", "Back"), ("Home", "Home", "Home"), ("Recents", "Recents", "Recent apps"), ("⏎", "Return", "Return"),
        ("Vol −", "VolumeDown", "Volume down"), ("Vol +", "VolumeUp", "Volume up"), ("Power", "Power", "Power"),
    ]

    private static let phoneShortcuts: [(label: String, chord: String)] = [
        ("Select all", "ctrl+a"), ("Copy", "ctrl+c"), ("Paste the phone's clipboard", "ctrl+v"),
    ]

    private var isPhone: Bool { stream.session?.isPhone ?? false }

    private var shortcuts: [(label: String, chord: String)] {
        stream.isTerminal ? Self.terminalShortcuts : isPhone ? Self.phoneShortcuts : isMac ? Self.macShortcuts : Self.shortcuts
    }

    private var isMac: Bool { stream.session?.isMac ?? false }

    var body: some View {
        VStack(spacing: 10) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    if !isPhone {
                        ForEach(Modifier.ordered(isMac: isMac)) { modifier in
                            keyButton(modifier.label(isMac: isMac), isOn: modifiers.contains(modifier)) {
                                modifiers.formSymmetricDifference([modifier])
                            }
                            .accessibilityAddTraits(modifiers.contains(modifier) ? .isSelected : [])
                            .accessibilityHint("Applies to the next key")
                        }
                        Divider().frame(height: 22)
                    }
                    ForEach(isPhone ? Self.phoneKeys : Self.keys, id: \.key) { item in
                        keyButton(item.label) { press(item.key) }.accessibilityLabel(item.name)
                    }
                }
                .padding(.horizontal, 12)
            }

            HStack(spacing: 6) {
                iconButton(stream.isTyping ? "keyboard.chevron.compact.down" : "keyboard", stream.isTyping ? "Hide" : "Keyboard") {
                    stream.isTyping.toggle()
                }
                iconButton("key.fill", "Sign in") {
                    stream.isTyping = false
                    showsQuickFill = true
                }
                Menu {
                    Button("Write text, then send it") {
                        stream.isTyping = false
                        showsCompose = true
                    }
                    Button("Paste this iPhone's clipboard") { paste() }
                    Menu("Shortcuts") {
                        ForEach(shortcuts, id: \.chord) { item in
                            Button(item.label) { stream.send([.key(item.chord)]) }
                        }
                    }
                    Button("Touch controls") { showsHelp = true }
                } label: {
                    captioned("ellipsis", "More")
                }
                .disabled(!stream.canSendInput)

                Spacer()

                handBack
            }
            .padding(.horizontal, 12)
        }
        .padding(.vertical, 10)
        .background(.bar)
        .background {
            KeyboardCapture(isActive: $stream.isTyping, onText: insert, onDelete: { press("BackSpace") })
                .frame(width: 1, height: 1)
                .opacity(0.01)
                .accessibilityHidden(true)
        }
        .sheet(isPresented: $showsQuickFill) {
            QuickFillView { stream.send($0) }
        }
        .alert("Write text, then send it", isPresented: $showsCompose) {
            TextField("Text", text: $composed)
            Button("Send") {
                stream.send(InputMapper.actions(forText: composed, modifiers: []))
                composed = ""
            }
            Button("Cancel", role: .cancel) { composed = "" }
        } message: {
            Text("It is typed where the cursor is on the computer.")
        }
        .alert("You're in control", isPresented: $showsHelp) {
            Button("Got it", role: .cancel) { hasSeenHelp = true }
        } message: {
            Text(stream.isTerminal
                 ? "Tap the screen to type. Swipe to scroll. Commands run as soon as you press Return.\n\nPinch to zoom in on small text. Use two fingers to move around."
                 : isPhone
                 ? "Tap, swipe and hold as you would on the phone itself. A drag plays when you lift your finger.\n\nPinch to zoom in. Use two fingers to move around."
                 : "Tap to click. Swipe to scroll. Hold to right-click, or hold and move to drag.\n\nPinch to zoom in on small buttons. Use two fingers to move around.")
        }
        .onChange(of: stream.canSendInput, initial: true) { _, isReady in
            if isReady && !hasSeenHelp { showsHelp = true }
        }
    }

    private func keyButton(_ label: String, isOn: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(label)
                .font(.footnote.weight(.medium))
                .foregroundStyle(isOn ? Color.white : Color.primary)
                .padding(.horizontal, 11)
                .frame(minWidth: 40, minHeight: 36)
                .background(isOn ? Color.accentColor : Color(.tertiarySystemFill), in: RoundedRectangle(cornerRadius: 8))
        }
        .buttonStyle(.plain)
        .disabled(!stream.canSendInput)
    }

    private func iconButton(_ symbol: String, _ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            captioned(symbol, label)
        }
        .disabled(!stream.canSendInput)
    }

    private func captioned(_ symbol: String, _ caption: String) -> some View {
        VStack(spacing: 3) {
            Image(systemName: symbol).font(.title3).frame(height: 22)
            Text(caption).font(.caption2)
        }
        .frame(minWidth: 58, minHeight: 44)
        .accessibilityElement(children: .combine)
    }

    /// Both ways of handing back are spelled out, because one of them sets the agent going again.
    @ViewBuilder
    private var handBack: some View {
        if stream.session?.status == .awaitingApproval {
            Button("Back to request") { release(resume: false) }
                .buttonStyle(.borderedProminent)
                .disabled(isBusy)
        } else {
            Menu {
                Button("Let the agent continue", systemImage: "play.fill") { release(resume: true) }
                Button("Keep it paused", systemImage: "pause.fill") { release(resume: false) }
            } label: {
                Text("I'm done")
            }
            .buttonStyle(.borderedProminent)
            .disabled(isBusy)
        }
    }

    private func insert(_ text: String) {
        stream.send(InputMapper.actions(forText: text, modifiers: modifiers))
        modifiers = []
    }

    private func press(_ key: String) {
        stream.send([.key(InputMapper.chord(key, modifiers: modifiers))])
        modifiers = []
    }

    private func paste() {
        guard let text = UIPasteboard.general.string, !text.isEmpty else {
            stream.errorMessage = "There is no text on this iPhone's clipboard."
            return
        }
        stream.send(InputMapper.actions(forText: text, modifiers: []))
    }

    private func release(resume: Bool) {
        stream.isTyping = false
        run(.init(command: .releaseControl, resume: resume))
    }
}
