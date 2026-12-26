import SwiftUI

/// A conversation with the agent, with the computer it is using on top (or beside it when there is room).
struct ChatView: View {
    @State private var model: ChatModel
    @State private var draft = ""
    @State private var isSending = false
    @State private var isBusy = false
    @State private var confirmsStop = false
    @State private var showsMemory = false
    @State private var isRenaming = false
    @State private var newTitle = ""
    @State private var inspected: TimelineEntry?
    @Environment(\.scenePhase) private var scenePhase

    init(id: String, api: APIClient) {
        _model = State(initialValue: ChatModel(id: id, api: api))
    }

    /// The task in progress, if there is one.
    private var live: SessionStream? { model.isWorking ? model.stream : nil }
    private var status: SessionStatus { live?.session?.status ?? .completed }

    var body: some View {
        GeometryReader { proxy in
            let isWide = proxy.size.width > 760
            let layout = isWide ? AnyLayout(HStackLayout(spacing: 0)) : AnyLayout(VStackLayout(spacing: 0))
            layout {
                if let live {
                    let fills = isWide || live.hasControl
                    LiveScreen(stream: live)
                        .frame(maxWidth: .infinity, maxHeight: fills ? .infinity : nil)
                        .frame(height: fills ? nil : live.screenHeight(in: proxy.size))
                }
                VStack(spacing: 0) {
                    if let live, live.hasControl {
                        if isWide { conversation }
                        ControlDeck(stream: live, isBusy: isBusy, run: run)
                    } else {
                        conversation
                        if let live, let approval = live.timeline.approval {
                            ApprovalCard(approval: approval, isBusy: isBusy, run: run)
                        }
                        bottomBar
                    }
                }
                .frame(maxWidth: isWide && live != nil ? 380 : .infinity)
            }
        }
        .overlay {
            if model.chat == nil {
                if let message = model.loadError {
                    LoadFailedView(title: "Can't open this chat", message: message) { await model.refresh() }
                } else {
                    ProgressView()
                }
            }
        }
        .navigationTitle(model.chat?.title ?? "Chat")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { toolbar }
        .toolbar(.hidden, for: .tabBar)
        .sheet(isPresented: $showsMemory) { MemoryView(model: model) }
        .sheet(item: $inspected) { entry in
            if let stream = model.stream { StepFrameView(entry: entry, stream: stream) }
        }
        .alert("Rename chat", isPresented: $isRenaming) {
            TextField("Name", text: $newTitle)
            Button("Rename") { change(ChatChange(title: newTitle)) }
            Button("Cancel", role: .cancel) {}
        }
        .confirmationDialog("Stop this task?", isPresented: $confirmsStop, titleVisibility: .visible) {
            Button("Stop task", role: .destructive) { run(.init(command: .cancel)) }
            Button("Keep running", role: .cancel) {}
        } message: {
            Text("The chat stays, and you can ask for something else afterwards.")
        }
        .errorAlert($model.errorMessage)
        .errorAlert(Binding(get: { model.stream?.errorMessage }, set: { model.stream?.errorMessage = $0 }))
        .sensoryFeedback(.warning, trigger: live?.timeline.approval?.id) { _, new in new != nil }
        .onChange(of: scenePhase, initial: true) { _, phase in
            if phase == .active { model.start() }
            if phase == .background { model.stop() }
        }
        .onChange(of: model.isWorking) { _, isWorking in
            guard !isWorking else { return }
            Task {
                await model.refresh()  // the agent may have saved something to memory
                // A message sent just as the agent finished becomes the next task.
                try? await Task.sleep(for: .seconds(1.5))
                await model.refresh()
            }
        }
        .onDisappear { model.stop() }
    }

    // MARK: Conversation

    private var conversation: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    ForEach(model.sessions) { session in
                        UserBubble(text: session.task)
                        if session.terminal {
                            AgentReply(session: session, api: model.api)
                        } else if let live {
                            progress(live)
                        }
                    }
                    Color.clear.frame(height: 1).id("end")
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .defaultScrollAnchor(.bottom)
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: "\(model.sessions.count) \(live?.timeline.entries.count ?? -1)") {
                withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo("end", anchor: .bottom) }
            }
        }
        .frame(maxHeight: .infinity)
    }

    @ViewBuilder
    private func progress(_ stream: SessionStream) -> some View {
        ForEach(stream.timeline.entries) { entry in
            if entry.frameSeq != nil {
                Button { inspected = entry } label: { TimelineRow(entry: entry) }
                    .buttonStyle(.plain)
                    .accessibilityHint("Shows the screen before this step")
            } else {
                TimelineRow(entry: entry)
            }
        }
        if status == .running || status == .starting || status == .created {
            HStack(spacing: 8) {
                ProgressView()
                Text(status == .running ? "Working" : "Connecting to the computer")
            }
            .font(.footnote)
            .foregroundStyle(.secondary)
        }
    }

    private var bottomBar: some View {
        VStack(spacing: 10) {
            if live != nil {
                HStack(spacing: 10) {
                    if status == .paused {
                        Button { run(.init(command: .resume)) } label: {
                            Label("Resume", systemImage: "play.fill").frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                    } else if status != .awaitingApproval {
                        Button { run(.init(command: .pause)) } label: {
                            Label("Pause", systemImage: "pause.fill").frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                        .disabled(status != .running)
                    }
                    Button { run(.init(command: .takeControl)) } label: {
                        Label("Take control", systemImage: "hand.tap.fill").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.bordered)
                    .disabled(status != .running && !status.isParked)
                }
                .lineLimit(1)
                .disabled(isBusy)
            }
            Composer(prompt: live == nil ? "Ask for the next thing" : "Add something while it works", text: $draft) { send() }
                .disabled(isSending || model.chat == nil)
        }
        .padding(12)
        .background(.bar)
    }

    // MARK: Toolbar

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            VStack(spacing: 1) {
                Text(model.chat?.title ?? "Chat").font(.subheadline.weight(.semibold)).lineLimit(1)
                if live != nil {
                    StatusLabel(status: status, text: "\(status.label) · \(model.computerName)").lineLimit(1)
                } else {
                    Text(model.computerName).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            .accessibilityElement(children: .combine)
        }
        ToolbarItem(placement: .topBarTrailing) {
            Menu {
                Button("Memory (\(model.chat?.memory.count ?? 0))", systemImage: "bookmark") { showsMemory = true }
                Button("Rename chat", systemImage: "pencil") {
                    newTitle = model.chat?.title ?? ""
                    isRenaming = true
                }
                if let options = model.options, let chat = model.chat {
                    if live == nil {
                        Picker("Computer", systemImage: "desktopcomputer", selection: binding(chat.backend) { ChatChange(backend: $0) }) {
                            ForEach(options.computers) { Text($0.label).tag($0.id) }
                        }
                        .pickerStyle(.menu)
                    }
                    Picker("Model for the next message", systemImage: "cpu", selection: binding(chat.model) { ChatChange(model: $0) }) {
                        ForEach(options.models) { Text($0.label).tag($0.id) }
                    }
                    .pickerStyle(.menu)
                }
                if live != nil {
                    Button("Stop task", systemImage: "stop.fill", role: .destructive) { confirmsStop = true }
                }
            } label: {
                Label("Chat options", systemImage: "ellipsis.circle")
            }
        }
    }

    private func binding(_ value: String, _ makeChange: @escaping (String) -> ChatChange) -> Binding<String> {
        Binding(get: { value }, set: { change(makeChange($0)) })
    }

    // MARK: Actions

    private func change(_ change: ChatChange) { Task { await model.change(change) } }

    private func send() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        isSending = true
        Task {
            if await model.send(text) { draft = "" }
            isSending = false
        }
    }

    private func run(_ request: ControlRequest) {
        guard !isBusy, let live else { return }
        isBusy = true
        Task {
            await live.control(request)
            isBusy = false
        }
    }
}

private struct UserBubble: View {
    let text: String

    var body: some View {
        Text(text)
            .textSelection(.enabled)
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .background(Color.accentColor.opacity(0.18), in: RoundedRectangle(cornerRadius: 18))
            .frame(maxWidth: .infinity, alignment: .trailing)
            .padding(.leading, 40)
    }
}

/// What came of a message, with a way to look back at how.
private struct AgentReply: View {
    let session: Session
    let api: APIClient

    var body: some View {
        let result = session.result
        VStack(alignment: .leading, spacing: 8) {
            if session.outcome != "completed" { Text(result.title).font(.headline) }
            Text(markdown: result.detail).textSelection(.enabled)
            if let advice = result.advice { Text(advice).foregroundStyle(.secondary) }
            NavigationLink {
                SessionView(id: session.id, session: session, api: api, runAgain: nil)
            } label: {
                Label("See what it did (^[\(session.steps) step](inflect: true))", systemImage: "list.bullet").font(.footnote)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct MemoryView: View {
    let model: ChatModel
    @State private var text = ""
    @Environment(\.dismiss) private var dismiss

    private var trimmed: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(model.chat?.memory ?? []) { note in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(note.text)
                            if note.by == "agent" { Text("Added by the agent").font(.caption).foregroundStyle(.secondary) }
                        }
                        .swipeActions {
                            Button("Forget", role: .destructive) { Task { await model.forget(note) } }
                        }
                    }
                    if model.chat?.memory.isEmpty ?? true { Text("Nothing yet").foregroundStyle(.secondary) }
                } footer: {
                    Text("The agent keeps these in mind for every message in this chat. Other chats can't see them. Swipe left to forget one.")
                }
                Section {
                    TextField("Example: backups are on the NAS", text: $text, axis: .vertical).lineLimit(1...4)
                    Button("Remember this") {
                        let note = trimmed
                        text = ""
                        Task { await model.remember(note) }
                    }
                    .disabled(trimmed.isEmpty)
                }
            }
            .navigationTitle("Memory")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
        }
    }
}
