import SwiftUI

/// Types a sign-in into the computer from iOS Passwords, a texted code, or the app's own vault.
/// The server logs only how many characters were typed. Anything left visible on screen still reaches the
/// model with its next screenshot.
/// Adapted from ghost-mac's QuickFillSheet.
struct QuickFillView: View {
    let send: ([InputAction]) -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase

    @State private var username = ""
    @State private var password = ""
    @State private var code = ""
    @State private var submits = true
    @State private var vault: [SavedSignIn]?
    @State private var label = ""
    @State private var message: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Username or email", text: $username)
                        .textContentType(.username)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("Password", text: $password)
                        .textContentType(.password)
                    Button("Fill username and password") { signIn(username, password) }
                        .disabled(username.isEmpty || password.isEmpty)
                    Button("Fill password only") { fill(password) }
                        .disabled(password.isEmpty)
                } footer: {
                    Text("Before you fill, tap the username field on the computer's screen. For the password only, tap the password field. What you fill is not logged or sent to the AI model, but the model does see the screen after you hand back.")
                }
                Section {
                    TextField("One-time code", text: $code)
                        .textContentType(.oneTimeCode)
                        .keyboardType(.numberPad)
                    Button("Fill code") { fill(code) }.disabled(code.isEmpty)
                }
                Section {
                    Toggle("Submit after filling", isOn: $submits)
                }
                vaultSection
                if let message {
                    Text(message).font(.footnote).foregroundStyle(.red)
                }
            }
            .navigationTitle("Fill a sign-in")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
        }
        .privacySensitive()
        .onChange(of: scenePhase) { _, phase in
            if phase == .background { vault = nil }  // lock again
        }
    }

    private var vaultSection: some View {
        Section {
            if let vault {
                if vault.isEmpty { Text("Nothing saved yet").foregroundStyle(.secondary) }
                ForEach(vault) { item in
                    Button { signIn(item.username, item.password) } label: {
                        VStack(alignment: .leading) {
                            Text(item.label)
                            Text(item.username).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                .onDelete { offsets in
                    var changed = vault
                    changed.remove(atOffsets: offsets)
                    store(changed)
                }
                HStack {
                    TextField("Name, such as Work email", text: $label)
                    Button("Save") {
                        store(vault + [SavedSignIn(label: label, username: username, password: password)])
                        label = ""
                    }
                    .buttonStyle(.borderless)
                    .disabled(label.isEmpty || username.isEmpty || password.isEmpty)
                }
            } else {
                Button { unlock() } label: { Label("Unlock saved sign-ins", systemImage: "lock") }
            }
        } header: {
            Text("Saved on this iPhone")
        } footer: {
            if vault != nil { Text("Tap a saved sign-in to fill it. To save one, enter its username and password above, then name it here.") }
        }
    }

    private func unlock() {
        message = nil
        Task {
            do { vault = try await SignInVault.unlock() } catch { message = error.localizedDescription }
        }
    }

    private func store(_ items: [SavedSignIn]) {
        do {
            try SignInVault.save(items)
            vault = items
            message = nil
        } catch {
            message = error.localizedDescription
        }
    }

    private func signIn(_ username: String, _ password: String) {
        send(InputMapper.signIn(username: username, password: password, submit: submits))
        dismiss()
    }

    private func fill(_ text: String) {
        send([.type(text)] + (submits ? [.key("Return")] : []))
        dismiss()
    }
}
