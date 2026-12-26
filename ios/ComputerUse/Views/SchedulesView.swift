import SwiftUI

struct SchedulesView: View {
    let api: APIClient
    @State private var schedules: [Schedule] = []
    @State private var hasLoaded = false
    @State private var isAdding = false
    @State private var errorMessage: String?
    @State private var loadError: String?
    @State private var deleting: Schedule?
    @State private var showsStarted = false

    var body: some View {
        NavigationStack {
            List {
                ForEach(schedules) { schedule in
                    row(schedule)
                        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                            Button("Delete") { deleting = schedule }.tint(.red)
                        }
                }
            }
            .overlay {
                if schedules.isEmpty {
                    if let loadError {
                        LoadFailedView(title: "Can't load your schedules", message: loadError) { await load() }
                    } else if hasLoaded {
                        ContentUnavailableView {
                            Label("No schedules", systemImage: "calendar.badge.clock")
                        } description: {
                            Text("Have the agent do a task by itself, every hour, day or weekday.")
                        }
                    } else {
                        ProgressView()
                    }
                }
            }
            .navigationTitle("Schedules")
            .safeAreaInset(edge: .bottom) {
                if hasLoaded { BottomAction(title: "New schedule", symbol: "plus") { isAdding = true } }
            }
            .confirmationDialog("Delete this schedule?", isPresented: Binding(
                get: { deleting != nil }, set: { if !$0 { deleting = nil } }
            ), titleVisibility: .visible, presenting: deleting) { schedule in
                Button("Delete schedule", role: .destructive) { perform { try await api.deleteSchedule(schedule.id) } }
            } message: { schedule in
                Text("“\(schedule.title)” will not run again.")
            }
            .alert("Started", isPresented: $showsStarted) {
                Button("OK", role: .cancel) {}
            } message: {
                Text("Watch it under Tasks.")
            }
            .task { await load() }
            .refreshable { await load() }
            .errorAlert($errorMessage)
            .sheet(isPresented: $isAdding) {
                NewScheduleView(api: api) { await load() }
            }
        }
    }

    private func row(_ schedule: Schedule) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            toggle(schedule)
            Button("Run now", systemImage: "play.fill") {
                perform {
                    try await api.runSchedule(schedule.id)
                    showsStarted = true
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
        }
        .padding(.vertical, 2)
    }

    private func toggle(_ schedule: Schedule) -> some View {
        Toggle(isOn: Binding(
            get: { schedule.isActive },
            set: { active in perform { try await api.setSchedule(schedule.id, active: active) } }
        )) {
            VStack(alignment: .leading, spacing: 4) {
                Text(schedule.title)
                Text(schedule.isActive ? schedule.triggerSummary : "Off. \(schedule.triggerSummary)").font(.caption).foregroundStyle(.secondary)
                if let run = schedule.lastRun {
                    Label("Last run: \(run.error ?? run.summary)", systemImage: run.status == "failed" ? "xmark.octagon" : "clock.arrow.circlepath")
                        .font(.caption)
                        .foregroundStyle(run.status == "failed" ? Color.red : Color.secondary)
                        .lineLimit(2)
                }
            }
        }
    }

    private func load() async {
        do {
            schedules = try await api.schedules()
            loadError = nil
        } catch is CancellationError {
            return
        } catch {
            if !Task.isCancelled { loadError = error.localizedDescription }
            return
        }
        hasLoaded = true
    }

    private func perform(_ action: @escaping () async throws -> Void) {
        Task {
            do {
                try await action()
                await load()
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }
}

private struct NewScheduleView: View {
    let api: APIClient
    let onSave: () async -> Void
    @Environment(\.dismiss) private var dismiss

    private enum Frequency: String, CaseIterable, Identifiable {
        case hourly, daily
        case weekly  // the server's default days for this are Monday to Friday
        var id: String { rawValue }
        var label: String { self == .weekly ? "Weekdays" : rawValue.capitalized }
    }

    @State private var title = ""
    @State private var plan = ""
    @State private var frequency = Frequency.daily
    @State private var time = Calendar.current.date(bySettingHour: 9, minute: 0, second: 0, of: .now) ?? .now
    @State private var options: ServerOptions?
    @State private var backend = ""
    @State private var modelID = ""
    @State private var isSaving = false
    @State private var errorMessage: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Name, such as Morning news", text: $title)
                    TextField("What should the agent do?", text: $plan, axis: .vertical).lineLimit(3...10)
                }
                Section {
                    Picker("Repeat", selection: $frequency) {
                        ForEach(Frequency.allCases) { Text($0.label).tag($0) }
                    }
                    if frequency != .hourly {
                        DatePicker("At", selection: $time, displayedComponents: .hourAndMinute)
                    }
                } footer: {
                    if frequency != .hourly { Text("This is the time on the server, which may be in another time zone.") }
                }
                if let options {
                    Section {
                        Picker("Computer", selection: $backend) {
                            ForEach(options.computers) { Text($0.label).tag($0.id) }
                        }
                        Picker("Model", selection: $modelID) {
                            ForEach(options.models) { Text($0.label).tag($0.id) }
                        }
                    } footer: {
                        if options.models.isEmpty { Text("This server has no AI model set up. Add an API key on the server to schedule tasks.") }
                    }
                }
                if let errorMessage { Text(errorMessage).foregroundStyle(.red) }
            }
            .navigationTitle("New schedule")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Create") { save() }
                        .disabled(title.isEmpty || plan.isEmpty || modelID.isEmpty || backend.isEmpty || isSaving)
                }
            }
            .task {
                do {
                    let loaded = try await ServerOptions.load(api)
                    backend = loaded.computers.first?.id ?? ""
                    modelID = loaded.defaultModel
                    options = loaded
                } catch {
                    errorMessage = error.localizedDescription
                }
            }
        }
    }

    private func save() {
        let parts = Calendar.current.dateComponents([.hour, .minute], from: time)
        let clock = String(format: "%02d:%02d", parts.hour ?? 9, parts.minute ?? 0)
        let request = NewScheduleRequest(title: title, plan: plan, backend: backend, model: modelID,
                                         trigger: .init(frequency: frequency.rawValue, timeOfDay: clock))
        isSaving = true
        Task {
            defer { isSaving = false }
            do {
                try await api.createSchedule(request)
                await onSave()
                dismiss()
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }
}
