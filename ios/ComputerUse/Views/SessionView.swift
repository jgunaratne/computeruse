import SwiftUI
import UIKit

struct SessionView: View {
    /// Offered when the task is over. Nil inside a chat, where you send another message instead.
    let runAgain: ((String) -> Void)?
    @State private var stream: SessionStream
    @State private var instruction = ""
    @State private var notice: String?
    @State private var isBusy = false
    @State private var confirmsStop = false
    @State private var inspected: TimelineEntry?
    @Environment(\.scenePhase) private var scenePhase

    init(id: String, session: Session?, api: APIClient, runAgain: ((String) -> Void)?) {
        self.runAgain = runAgain
        _stream = State(initialValue: SessionStream(id: id, session: session, api: api))
    }

    private var status: SessionStatus { stream.session?.status ?? .unknown }

    var body: some View {
        GeometryReader { proxy in
            VStack(spacing: 0) {
                LiveScreen(stream: stream)
                    .frame(maxWidth: .infinity, maxHeight: stream.hasControl ? .infinity : nil)
                    .frame(height: stream.hasControl ? nil : stream.screenHeight(in: proxy.size))
                if stream.hasControl {
                    ControlDeck(stream: stream, isBusy: isBusy, run: run)
                } else {
                    if let approval = stream.timeline.approval {
                        ApprovalCard(approval: approval, isBusy: isBusy, run: run)
                    }
                    TimelineList(entries: stream.timeline.entries, result: result) { inspected = $0 }
                    if !stream.isOver {
                        liveControls
                    } else if let runAgain, let task = stream.session?.task {
                        BottomAction(title: "Edit and run again", symbol: "arrow.clockwise") { runAgain(task) }
                    }
                }
            }
        }
        .navigationTitle(stream.session?.task ?? "Task")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { toolbar }
        .toolbar(.hidden, for: .tabBar)
        .sheet(item: $inspected) { StepFrameView(entry: $0, stream: stream) }
        .confirmationDialog("Stop this task?", isPresented: $confirmsStop, titleVisibility: .visible) {
            Button("Stop task", role: .destructive) { run(.init(command: .cancel)) }
            Button("Keep running", role: .cancel) {}
        } message: {
            Text("It can't be continued afterwards. To step in for a moment, pause it or take control instead.")
        }
        .errorAlert($stream.errorMessage)
        .sensoryFeedback(.warning, trigger: stream.timeline.approval?.id) { _, new in new != nil }
        .onChange(of: scenePhase, initial: true) { _, phase in
            if phase == .active { stream.start() }
            if phase == .background { stream.stop() }
        }
        .onDisappear { stream.stop() }
        .onAppear { stream.start() }
    }

    private var result: Copy.Result? { stream.isOver ? stream.session?.result : nil }

    private var liveControls: some View {
        VStack(spacing: 10) {
            if let hint {
                Text(hint)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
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

            Composer(prompt: "Message the agent", text: $instruction) { sendInstruction() }
        }
        .padding(12)
        .background(.bar)
    }

    private var hint: String? {
        if let notice { return notice }
        switch status {
        case .created, .starting: return "Starting the computer. This can take a few seconds."
        case .paused: return "The agent is paused. Resume it, or take control to do something yourself."
        default: return nil
        }
    }

    private func sendInstruction() {
        let text = instruction.trimmingCharacters(in: .whitespacesAndNewlines)
        instruction = ""
        Task {
            guard await stream.control(.init(command: .instruct, text: text)) else {
                if instruction.isEmpty { instruction = text }  // give the words back to try again
                return
            }
            notice = status == .paused
                ? "Sent. The agent reads it when you resume."
                : "Sent. The agent reads it before its next step."
            try? await Task.sleep(for: .seconds(5))
            notice = nil
        }
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .principal) {
            VStack(spacing: 1) {
                Text(stream.session?.task ?? "Task").font(.subheadline.weight(.semibold)).lineLimit(1)
                StatusLabel(status: status, text: stream.session?.statusText ?? "Connecting")
            }
            .accessibilityElement(children: .combine)
        }
        ToolbarItem(placement: .topBarTrailing) {
            Menu {
                if let session = stream.session {
                    Section("Model: \(session.model)") {
                        if let cost = session.costUSD {
                            Text("Cost so far: \(cost.formatted(.currency(code: "USD").precision(.fractionLength(2...4))))")
                        }
                    }
                    if !stream.isOver, let limit = stream.maxSteps {
                        Section("Step \(session.steps) of \(limit)") {
                            if status == .paused && !stream.hasControl {
                                Button("Do one step, then pause") { run(.init(command: .step)) }
                            }
                            Button("Allow 20 more steps") { run(.init(command: .budget, maxSteps: min(5000, limit + 20))) }
                            Button("Allow 100 more steps") { run(.init(command: .budget, maxSteps: min(5000, limit + 100))) }
                        }
                    }
                }
                if !stream.isOver {
                    Button("Stop task", systemImage: "stop.fill", role: .destructive) { confirmsStop = true }
                }
            } label: {
                Label("Task options", systemImage: "ellipsis.circle")
            }
        }
    }

    private func run(_ request: ControlRequest) {
        guard !isBusy else { return }
        isBusy = true
        Task {
            await stream.control(request)
            isBusy = false
        }
    }
}

extension SessionStream {
    /// As wide as the phone, but never so tall that it leaves no room for what the agent says.
    func screenHeight(in size: CGSize) -> CGFloat {
        max(1, min(size.width * displaySize.height / displaySize.width, size.height * 0.45))
    }
}

struct LiveScreen: View {
    let stream: SessionStream

    var body: some View {
        RemoteScreen(image: stream.screen, displaySize: stream.displaySize, isInteractive: stream.canSendInput,
                     markers: stream.timeline.lastPoints) { stream.touch($0) }
            .overlay {
                if stream.screen == nil {
                    Text(stream.isOver ? "There is no screenshot of this task" : "The screen will appear here")
                        .font(.callout)
                        .foregroundStyle(.white.opacity(0.7))
                }
            }
            .overlay(alignment: .top) {
                if !stream.isConnected && !stream.isOver {
                    banner("Reconnecting")
                } else if stream.hasControl && !stream.canSendInput {
                    banner("One moment. The agent is finishing a step.")
                }
            }
    }

    private func banner(_ text: String) -> some View {
        HStack(spacing: 8) {
            ProgressView()
            Text(text).font(.footnote)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(.regularMaterial, in: Capsule())
        .padding(.top, 8)
    }
}

struct ApprovalCard: View {
    let approval: PendingApproval
    let isBusy: Bool
    let run: (ControlRequest) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Approve this step?", systemImage: "hand.raised.fill")
                .font(.headline)
                .foregroundStyle(.orange)
            if let text = approval.textToType {
                Text("The agent wants to type:").font(.callout)
                // The whole text: approving a command you can only see the start of is not approval.
                ScrollView {
                    Text(text)
                        .font(.callout.monospaced())
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 110)
                .fixedSize(horizontal: false, vertical: true)
            } else {
                VStack(alignment: .leading, spacing: 2) {
                    Text("The agent wants to: \(approval.summary)")
                    if approval.hasTarget { Text("Look for the orange circle on the screen.").foregroundStyle(.secondary) }
                }
                .font(.callout)
            }
            Text("Why it asked: \(approval.reason).\nIf you reject it, or don't answer in time, the agent looks for another way.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            HStack {
                Button(role: .destructive) {
                    run(.init(command: .reject, approvalID: approval.id))
                } label: {
                    Text("Reject").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
                Button {
                    run(.init(command: .approve, approvalID: approval.id))
                } label: {
                    Text("Approve").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
            }
            .disabled(isBusy)
        }
        .padding(14)
        .background(Color.orange.opacity(0.12))
    }
}

private struct TimelineList: View {
    let entries: [TimelineEntry]
    let result: Copy.Result?
    let inspect: (TimelineEntry) -> Void

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 12) {
                    ForEach(entries) { entry in
                        if entry.frameSeq != nil {
                            Button { inspect(entry) } label: { TimelineRow(entry: entry) }
                                .buttonStyle(.plain)
                                .accessibilityHint("Shows the screen before this step")
                        } else {
                            TimelineRow(entry: entry)
                        }
                    }
                    if let result {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(result.title).font(.headline)
                            Text(result.detail).textSelection(.enabled)
                            if let advice = result.advice { Text(advice).foregroundStyle(.secondary) }
                        }
                        .padding(14)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
                    }
                    Color.clear.frame(height: 1).id("end")
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .defaultScrollAnchor(.bottom)
            .onChange(of: result) { proxy.scrollTo("end", anchor: .bottom) }
            .onChange(of: entries.count) {
                withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo("end", anchor: .bottom) }
            }
        }
    }
}

struct TimelineRow: View {
    let entry: TimelineEntry

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: symbol)
                .font(.footnote)
                .foregroundStyle(color)
                .frame(width: 18)
            VStack(alignment: .leading, spacing: 3) {
                Text(markdown: entry.title).font(isStep ? .callout.weight(.medium) : .callout).lineLimit(isStep ? 3 : nil)
                if let detail = entry.detail, !detail.isEmpty {
                    Text(markdown: detail).font(.footnote).foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 0)
            if entry.frameSeq != nil {
                Image(systemName: "photo").font(.caption).foregroundStyle(.tertiary)
            }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var isStep: Bool {
        if case .step = entry.kind { return true }
        return false
    }

    private var symbol: String {
        switch entry.kind {
        case .thought: return "text.bubble"
        case .thinking: return "brain"
        case .step(.pending): return "circle.dotted"
        case .step(.succeeded): return "checkmark"
        case .step(.failed): return "xmark"
        case .step(.blocked): return "nosign"
        case .note: return "info.circle"
        case .warning: return "exclamationmark.triangle"
        case .problem: return "xmark.octagon"
        case .person: return "person.fill"
        }
    }

    private var color: Color {
        switch entry.kind {
        case .step(.succeeded): return .green
        case .step(.failed), .problem: return .red
        case .step(.blocked), .warning: return .orange
        case .person: return .accentColor
        default: return .secondary
        }
    }
}

/// The screen the model was looking at when it chose a step, with the target marked.
struct StepFrameView: View {
    let entry: TimelineEntry
    let stream: SessionStream
    @State private var image: UIImage?
    @State private var failed = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            RemoteScreen(image: image, displaySize: stream.displaySize, isInteractive: false,
                         markers: image == nil ? [] : entry.points)
                .overlay {
                    if failed {
                        Text("That screenshot is no longer on the server").foregroundStyle(.white)
                    } else if image == nil {
                        ProgressView().tint(.white)
                    }
                }
                .navigationTitle(entry.title)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
                }
        }
        .task {
            guard let seq = entry.frameSeq, let data = try? await stream.api.frame(session: stream.id, seq: seq) else {
                failed = true
                return
            }
            image = UIImage(data: data)
            failed = image == nil
        }
    }
}
