import SwiftUI
import UIKit

/// Adds a server: scan the code from `computeruse pair`, or paste the access link.
struct PairView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @Environment(\.isPresented) private var isPresented

    @State private var address = ""
    @State private var token = ""
    @State private var isScanning = false
    @State private var isConnecting = false
    @State private var errorMessage: String?
    @State private var exposedServer: ServerProfile?

    private var candidate: ServerProfile? { ServerProfile.parse(address, token: token) }

    var body: some View {
        NavigationStack {
            Form {
                if !isPresented {
                    Section {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("Your agent's computer, on your iPhone").font(.title2.bold())
                            Text("Give it tasks, watch it work, approve risky steps, and take over when it needs you.")
                                .foregroundStyle(.secondary)
                        }
                        .listRowBackground(Color.clear)
                        .listRowInsets(EdgeInsets())
                    }
                }
                if let errorMessage {
                    Label(errorMessage, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red)
                }
                Section {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("On the computer running computeruse, enter these in two terminals:")
                        Text("computeruse serve --host 0.0.0.0\ncomputeruse pair")
                            .font(.footnote.monospaced())
                            .textSelection(.enabled)
                        Button {
                            errorMessage = nil
                            isScanning = true
                        } label: {
                            Label("Scan the code it shows", systemImage: "qrcode.viewfinder")
                                .font(.headline)
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.large)
                        .disabled(isConnecting)
                    }
                    .padding(.vertical, 4)
                }

                Section {
                    TextField("Paste the link", text: $address)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("Access token, if not in the link", text: $token)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } header: {
                    Text("Can't scan?")
                }

                Section {
                    Button {
                        if let candidate { connect(candidate) }
                    } label: {
                        if isConnecting { ProgressView() } else { Text("Connect") }
                    }
                    .disabled(candidate == nil || isConnecting)
                }
            }
            .navigationTitle(isPresented ? "Add a server" : "Connect")
            .toolbar {
                if isPresented {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                }
            }
            .sheet(isPresented: $isScanning) { scanner }
            .confirmationDialog("This connection is not encrypted", isPresented: Binding(
                get: { exposedServer != nil }, set: { if !$0 { exposedServer = nil } }
            ), titleVisibility: .visible, presenting: exposedServer) { server in
                Button("Connect anyway", role: .destructive) { connect(server, allowExposed: true) }
            } message: { server in
                Text("\(server.name) is on the public internet without HTTPS. Someone in between could see the screen, read what you type and take over. Use HTTPS or Tailscale instead.")
            }
        }
    }

    private var scanner: some View {
        NavigationStack {
            QRScanner { code in
                isScanning = false
                address = code
                if let server = ServerProfile.parse(code) {
                    connect(server)
                } else {
                    errorMessage = "That isn't a computeruse pairing code. Scan the one shown by computeruse pair."
                }
            } onUnavailable: {
                isScanning = false
                errorMessage = "The camera is not available. Allow it in Settings, or paste the link."
            }
            .ignoresSafeArea()
            .navigationTitle("Scan pairing code")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { isScanning = false }
                }
            }
        }
    }

    private func connect(_ server: ServerProfile, allowExposed: Bool = false) {
        if server.isExposed && !allowExposed {
            exposedServer = server
            return
        }
        errorMessage = nil
        isConnecting = true
        Task {
            defer { isConnecting = false }
            do {
                try await model.pair(server)
                dismiss()
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }
}

struct ServersView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var isAdding = false

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(model.servers) { server in
                        Button {
                            if server.id != model.active?.id { model.select(server) }
                            dismiss()
                        } label: {
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(server.name).foregroundStyle(.primary)
                                    Text(server.baseURL.absoluteString).font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                if server.id == model.active?.id {
                                    Image(systemName: "checkmark").accessibilityLabel("In use")
                                }
                            }
                        }
                    }
                    .onDelete { offsets in
                        for server in offsets.map({ model.servers[$0] }) { model.remove(server) }
                    }
                } footer: {
                    Text("Tap a server to use it. Swipe left to remove it from this iPhone.")
                }
                Button("Add a server") { isAdding = true }
            }
            .sheet(isPresented: $isAdding) { PairView() }
            .navigationTitle("Servers")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
        }
    }
}
