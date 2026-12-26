import SwiftUI
import UIKit

/// An invisible first responder that brings up the iOS keyboard and hands over what is typed, unaltered.
/// Ported from ghost-mac's RemoteKeyboardCaptureView.
struct KeyboardCapture: UIViewRepresentable {
    @Binding var isActive: Bool
    let onText: (String) -> Void
    let onDelete: () -> Void

    func makeUIView(context: Context) -> KeyboardCaptureView { KeyboardCaptureView() }

    func updateUIView(_ view: KeyboardCaptureView, context: Context) {
        view.onText = onText
        view.onDelete = onDelete
        let isActive = $isActive
        view.onResign = { if isActive.wrappedValue { isActive.wrappedValue = false } }
        guard self.isActive != view.isFirstResponder else { return }
        // Changing the responder during a SwiftUI update is not allowed; do it right after.
        DispatchQueue.main.async {
            if isActive.wrappedValue {
                if view.window != nil { view.becomeFirstResponder() }
            } else {
                view.resignFirstResponder()
            }
        }
    }
}

final class KeyboardCaptureView: UIView, UIKeyInput {
    var onText: (String) -> Void = { _ in }
    var onDelete: () -> Void = {}
    var onResign: () -> Void = {}

    // Passwords, addresses and commands must arrive exactly as typed, and stay out of the keyboard's learning.
    var autocorrectionType: UITextAutocorrectionType = .no
    var autocapitalizationType: UITextAutocapitalizationType = .none
    var spellCheckingType: UITextSpellCheckingType = .no
    var smartQuotesType: UITextSmartQuotesType = .no
    var smartDashesType: UITextSmartDashesType = .no
    var smartInsertDeleteType: UITextSmartInsertDeleteType = .no

    override var canBecomeFirstResponder: Bool { true }
    var hasText: Bool { true }  // keeps the delete key enabled

    func insertText(_ text: String) { onText(text) }
    func deleteBackward() { onDelete() }

    @discardableResult
    override func resignFirstResponder() -> Bool {
        let resigned = super.resignFirstResponder()
        if resigned { DispatchQueue.main.async { [weak self] in self?.onResign() } }
        return resigned
    }
}
