import SwiftUI

struct SessionDraft: Identifiable {
    let id = UUID()
    var task = ""
}

/// What the server can run right now, shared by the task and schedule forms.
struct ServerOptions {
    var config: ServerConfig
    var backends: [Backend]
    var demos: [DemoTask]

    static func load(_ api: APIClient) async throws -> ServerOptions {
        async let config = api.config()
        async let backends = api.backends()
        async let demos = api.demoTasks()
        return try await ServerOptions(config: config, backends: backends, demos: demos)
    }

    var models: [ModelInfo] { config.models.filter(\.available) }
    var computers: [Backend] { backends.filter(\.available) }
    var defaultModel: String {
        models.contains { $0.id == config.model } ? config.model : models.first?.id ?? ""
    }
}

struct NewSessionView: View {
    let api: APIClient
    let onCreate: (Session) -> Void
    @Environment(\.dismiss) private var dismiss

    private enum Mode: String, CaseIterable, Identifiable {
        case model = "My task"
        case demo = "Try a demo"
        var id: String { rawValue }
    }

    @State private var task: String
    @State private var options: ServerOptions?
    @State private var mode = Mode.model
    @State private var backend = ""
    @State private var modelID = ""
    @State private var demoID = ""
    @State private var maxSteps = 40
    @State private var domains = ""
    @State private var startPaused = false
    @State private var isStarting = false
    @State private var errorMessage: String?
    @StateObject private var dictation = Dictation()

    init(api: APIClient, draft: SessionDraft, onCreate: @escaping (Session) -> Void) {
        self.api = api
        self.onCreate = onCreate
        _task = State(initialValue: draft.task)
    }

    private var trimmedTask: String { task.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var stepChoices: [Int] {
        Set([20, 40, 100, 250, 500, 1000, maxSteps]).sorted()
    }

    private var demo: DemoTask? { options?.demos.first { $0.id == demoID } }

    private var canStart: Bool {
        guard options != nil, !isStarting else { return false }
        return mode == .demo ? demo != nil : !trimmedTask.isEmpty && !modelID.isEmpty && !backend.isEmpty
    }

    var body: some View {
        NavigationStack {
            Form {
                if let options {
                    Picker("What to run", selection: $mode) {
                        ForEach(Mode.allCases) { Text($0.rawValue).tag($0) }
                    }
                    .pickerStyle(.segmented)
                    if mode == .model { modelSections(options) } else { demoSection(options) }
                } else if errorMessage == nil {
                    HStack {
                        ProgressView()
                        Text("Checking what the server can run")
                    }
                }
                if let message = errorMessage ?? dictation.errorMessage {
                    Text(message).foregroundStyle(.red)
                }
            }
            .navigationTitle("New task")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
            .safeAreaInset(edge: .bottom) {
                BottomAction(title: "Start task", symbol: "play.fill", isBusy: isStarting) { start() }
                    .disabled(!canStart)
            }
            .task { await load() }
            .onDisappear { dictation.cancel() }
        }
    }

    @ViewBuilder
    private func modelSections(_ options: ServerOptions) -> some View {
        Section("What should the agent do?") {
            HStack(alignment: .top) {
                TextField("Example: Find the population of Iceland on Wikipedia", text: $task, axis: .vertical).lineLimit(3...10)
                DictationButton(dictation: dictation, text: $task)
            }
        }
        Section {
            Picker("Computer", selection: $backend) {
                ForEach(options.computers) { Text($0.label).tag($0.id) }
            }
            if options.models.isEmpty {
                Text("This server has no AI model set up, so it can't run your own tasks yet. Add an API key on the server, or try a demo.")
                    .foregroundStyle(.secondary)
            } else {
                Picker("Model", selection: $modelID) {
                    ForEach(options.models) { Text($0.label).tag($0.id) }
                }
            }
        } footer: {
            if options.computers.first(where: { $0.id == backend })?.isolated == false {
                Text("Careful: this is the real desktop of that machine, with its open windows and files.")
            }
        }
        Section {
            Picker("Stop after", selection: $maxSteps) {
                ForEach(stepChoices, id: \.self) { Text("\($0) steps").tag($0) }
            }
            TextField("Any site, or list the allowed ones", text: $domains)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            Toggle("Start paused, so I can sign in first", isOn: $startPaused)
        } header: {
            Text("Optional")
        } footer: {
            Text("A step is one click, key press or scroll. To limit sites, separate them with commas: example.com, wikipedia.org.")
        }
    }

    private func demoSection(_ options: ServerOptions) -> some View {
        Section {
            Picker("Demo", selection: $demoID) {
                ForEach(options.demos) { Text(Copy.demoTitle($0.id)).tag($0.id) }
            }
            .pickerStyle(.navigationLink)
            if let demo { Text(demo.instruction).foregroundStyle(.secondary) }
        } footer: {
            Text("Plays a prepared task on the computer so you can see how it works. It uses no AI model and costs nothing.")
        }
    }

    private func load() async {
        guard options == nil else { return }
        do {
            let loaded = try await ServerOptions.load(api)
            backend = loaded.computers.first?.id ?? ""
            modelID = loaded.defaultModel
            demoID = loaded.demos.first?.id ?? ""
            maxSteps = loaded.config.defaults.maxSteps
            mode = loaded.models.isEmpty ? .demo : .model
            options = loaded
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func start() {
        var request: NewSessionRequest
        if mode == .demo, let demo {
            request = NewSessionRequest(task: demo.instruction, backend: demo.backend, model: "scripted", demoTask: demo.id)
        } else {
            request = NewSessionRequest(task: trimmedTask, backend: backend, model: modelID)
            request.overrides.maxSteps = maxSteps
            request.startPaused = startPaused
            let allowed = domains.split(whereSeparator: { ", \n".contains($0) }).map(String.init)
            if !allowed.isEmpty { request.guardrails = NewSessionRequest.Guardrails(allowedDomains: allowed) }
        }
        errorMessage = nil
        isStarting = true
        Task {
            defer { isStarting = false }
            do {
                let session = try await api.createSession(request)
                dismiss()
                onCreate(session)
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }
}
