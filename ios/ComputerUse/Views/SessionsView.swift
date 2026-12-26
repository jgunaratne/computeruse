import SwiftUI

struct SessionsView: View {
    let feed: SessionFeed

    @State private var path: [String] = []
    @State private var draft: SessionDraft?
    @State private var showsServers = false

    private var active: [Session] { feed.sessions.filter { !$0.terminal && $0.status != .awaitingApproval } }
    private var finished: [Session] { feed.sessions.filter(\.terminal) }

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if let message = feed.errorMessage, !feed.sessions.isEmpty {
                    Label(message, systemImage: "wifi.exclamationmark").foregroundStyle(.red)
                }
                section("Waiting for you", feed.needingApproval)
                section("In progress", active)
                section("Finished", finished)
            }
            .overlay {
                if feed.sessions.isEmpty {
                    if let message = feed.errorMessage {
                        LoadFailedView(title: "Can't load your tasks", message: message) { await feed.refresh() }
                    } else if feed.hasLoaded {
                        ContentUnavailableView {
                            Label("No tasks yet", systemImage: "cursorarrow.rays")
                        } description: {
                            Text("Describe something to do on the computer, such as finding a page or filling in a form. You can watch and step in at any time.")
                        }
                    } else {
                        ProgressView()
                    }
                }
            }
            .refreshable { await feed.refresh() }
            .safeAreaInset(edge: .bottom) {
                if feed.hasLoaded {
                    BottomAction(title: "New task", symbol: "plus") { draft = SessionDraft() }
                }
            }
            .navigationTitle("Tasks")
            .navigationDestination(for: String.self) { id in
                SessionView(id: id, session: feed.sessions.first { $0.id == id }, api: feed.api) { task in
                    draft = SessionDraft(task: task)
                }
            }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    ServerButton(name: feed.api.server.name) { showsServers = true }
                }
            }
            .sheet(isPresented: $showsServers) { ServersView() }
            .sheet(item: $draft) { draft in
                NewSessionView(api: feed.api, draft: draft) { session in
                    feed.insert(session)
                    path = [session.id]
                }
            }
        }
    }

    @ViewBuilder
    private func section(_ title: String, _ sessions: [Session]) -> some View {
        if !sessions.isEmpty {
            Section(title) {
                ForEach(sessions) { session in
                    NavigationLink(value: session.id) { SessionRow(session: session) }
                }
            }
        }
    }
}

private struct SessionRow: View {
    let session: Session

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(session.task).lineLimit(2)
            HStack {
                StatusLabel(status: session.status, text: session.statusText)
                Spacer()
                Text(session.created, format: .relative(presentation: .numeric, unitsStyle: .abbreviated))
            }
            .font(.caption)
            .foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
    }
}
