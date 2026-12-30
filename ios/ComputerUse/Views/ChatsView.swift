import SwiftUI

/// The chats, with the open one beside them on an iPad and on top of them on an iPhone.
struct ChatsView: View {
    let feed: SessionFeed

    @State private var chats: [Chat] = []
    @State private var names: [String: String] = [:]
    @State private var hasLoaded = false
    @State private var loadError: String?
    @State private var errorMessage: String?
    @State private var openID: String?
    @State private var column = NavigationSplitViewColumn.sidebar
    @State private var isStarting = false
    @State private var deleting: Chat?
    @State private var showsServers = false

    /// Changes whenever a task starts, stops or needs an answer.
    private var activity: [String] { feed.sessions.map { "\($0.id)\($0.status.rawValue)" } }

    var body: some View {
        NavigationSplitView(preferredCompactColumn: $column) {
            List(selection: $openID) {
                ForEach(chats) { chat in
                    NavigationLink(value: chat.id) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(chat.title).lineLimit(1)
                            state(of: chat)
                        }
                    }
                    .swipeActions {
                        Button("Delete", role: .destructive) { deleting = chat }
                    }
                }
            }
            .overlay { if chats.isEmpty { empty } }
            .refreshable { await load() }
            .safeAreaInset(edge: .bottom) {
                if hasLoaded { BottomAction(title: "New chat", symbol: "square.and.pencil") { isStarting = true } }
            }
            .navigationTitle("Chats")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { ServerButton(name: feed.api.server.name) { showsServers = true } }
            }
        } detail: {
            NavigationStack {
                if let openID {
                    ChatView(id: openID, api: feed.api).id(openID)
                } else {
                    ContentUnavailableView("Choose a chat, or start a new one", systemImage: "bubble.left.and.text.bubble.right")
                }
            }
        }
        .sheet(isPresented: $showsServers) { ServersView() }
        .sheet(isPresented: $isStarting) {
            NewChatView(api: feed.api) { id in
                Task {
                    await load()
                    openID = id
                    column = .detail
                }
            }
        }
        .confirmationDialog("Delete this chat?", isPresented: Binding(
            get: { deleting != nil }, set: { if !$0 { deleting = nil } }
        ), titleVisibility: .visible, presenting: deleting) { chat in
            Button("Delete chat", role: .destructive) { delete(chat) }
        } message: { _ in
            Text("Its history and memory go with it. A task it is working on stops.")
        }
        .errorAlert($errorMessage)
        .task(id: activity) { await load() }
        .task {
            guard let backends = try? await feed.api.backends() else { return }
            names = Dictionary(backends.map { ($0.id, $0.label) }, uniquingKeysWith: { first, _ in first })
        }
    }

    @ViewBuilder
    private var empty: some View {
        if let loadError {
            LoadFailedView(title: "Can't load your chats", message: loadError) { await load() }
        } else if hasLoaded {
            ContentUnavailableView {
                Label("No chats yet", systemImage: "bubble.left.and.text.bubble.right")
            } description: {
                Text("Pick a computer and say what you need. Each chat keeps its own history and memory.")
            }
        } else {
            ProgressView()
        }
    }

    @ViewBuilder
    private func state(of chat: Chat) -> some View {
        let computer = names[chat.backend] ?? chat.backend
        switch chat.status {
        case .awaitingApproval: StatusLabel(status: .awaitingApproval, text: "Needs approval")
        case .created, .starting, .running: StatusLabel(status: .running, text: "Working on \(computer)")
        case .paused: StatusLabel(status: .paused, text: "Paused")
        default:
            Text("\(computer) · \(chat.updated.formatted(.relative(presentation: .named)))")
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
    }

    private func load() async {
        do {
            chats = try await feed.api.chats()
            loadError = nil
            hasLoaded = true
        } catch is CancellationError {
            return
        } catch {
            if !Task.isCancelled { loadError = error.localizedDescription }
        }
    }

    private func delete(_ chat: Chat) {
        Task {
            do {
                try await feed.api.deleteChat(chat.id)
                if openID == chat.id { openID = nil }
            } catch {
                errorMessage = error.localizedDescription
            }
            await load()
        }
    }
}

struct NewChatView: View {
    let api: APIClient
    let onCreate: (String) -> Void
    @Environment(\.dismiss) private var dismiss

    @AppStorage("lastComputer") private var lastComputer = ""
    @AppStorage("lastModel") private var lastModel = ""
    @State private var options: ServerOptions?
    @State private var backend = ""
    @State private var modelID = ""
    @State private var text = ""
    @State private var isSending = false
    @State private var errorMessage: String?

    private var unreachable: [Backend] { options?.backends.filter { $0.isMachine && !$0.available } ?? [] }

    var body: some View {
        NavigationStack {
            Form {
                if let options {
                    Section {
                        Picker("Computer", selection: $backend) {
                            ForEach(options.computers) { Text($0.label).tag($0.id) }
                        }
                        if options.models.isEmpty {
                            Text("No model is available on this server. Set an API key in its .env and restart it, or start LM Studio and press Look again in the console.")
                                .foregroundStyle(.red)
                        } else {
                            Picker("Model", selection: $modelID) {
                                ForEach(options.models) { Text($0.label).tag($0.id) }
                            }
                        }
                    } footer: {
                        if options.computers.first(where: { $0.id == backend })?.isolated == false {
                            Text("Not isolated: actions run on the live system. Risky actions need your approval, and you can take control at any time.")
                        }
                    }
                    if !unreachable.isEmpty {
                        Section("Not available right now") {
                            ForEach(unreachable) { machine in
                                VStack(alignment: .leading) {
                                    Text(machine.label)
                                    if let reason = machine.reason { Text(reason).font(.footnote).foregroundStyle(.secondary) }
                                }
                            }
                        }
                    }
                } else if let errorMessage {
                    Text(errorMessage).foregroundStyle(.red)
                    Button("Try again") { Task { await load() } }
                } else {
                    HStack {
                        ProgressView()
                        Text("Checking your computers")
                    }
                }
            }
            .safeAreaInset(edge: .bottom) {
                VStack(alignment: .leading, spacing: 8) {
                    if options != nil, let errorMessage { Text(errorMessage).font(.footnote).foregroundStyle(.red) }
                    if isSending { ProgressView("Starting") }
                    Composer(prompt: "What should the agent do?", text: $text) { start() }
                        .disabled(isSending || backend.isEmpty || modelID.isEmpty)
                }
                .padding(12)
                .background(.bar)
            }
            .navigationTitle("New chat")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
            .task { if options == nil { await load() } }
        }
    }

    private func load() async {
        errorMessage = nil
        do {
            let loaded = try await ServerOptions.load(api)
            backend = (loaded.computers.first { $0.id == lastComputer } ?? loaded.computers.first)?.id ?? ""
            modelID = loaded.models.contains { $0.id == lastModel } ? lastModel : loaded.defaultModel
            options = loaded
        } catch is CancellationError {
            return
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func start() {
        errorMessage = nil
        isSending = true
        Task {
            defer { isSending = false }
            do {
                let chat = try await api.createChat(backend: backend, model: modelID)
                do {
                    _ = try await api.sendMessage(text, chat: chat.id)
                } catch {
                    try? await api.deleteChat(chat.id)  // an empty chat is only clutter; the words stay here
                    throw error
                }
                lastComputer = backend
                lastModel = modelID
                dismiss()
                onCreate(chat.id)
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }
}
