import Foundation
import Observation

/// One chat: its messages, its memory, and a live connection to the task it is working on.
@MainActor
@Observable
final class ChatModel {
    let id: String
    let api: APIClient
    private(set) var chat: Chat?
    private(set) var stream: SessionStream?
    private(set) var options: ServerOptions?
    /// The chat could not be opened at all.
    private(set) var loadError: String?
    var errorMessage: String?

    @ObservationIgnored private var isActive = false

    init(id: String, api: APIClient) {
        self.id = id
        self.api = api
    }

    var sessions: [Session] {
        (chat?.sessions ?? []).map { $0.id == stream?.id ? stream?.session ?? $0 : $0 }
    }

    var isWorking: Bool { stream.map { !$0.isOver } ?? false }

    var computerName: String {
        guard let chat else { return "" }
        return options?.backends.first { $0.id == chat.backend }?.label ?? chat.backend
    }

    // MARK: Lifecycle

    func start() {
        isActive = true
        stream?.start()
        Task { await refresh() }
    }

    func stop() {
        isActive = false
        stream?.stop()
    }

    func refresh() async {
        do {
            show(try await api.chat(id))
            loadError = nil
            if options == nil { options = try? await ServerOptions.load(api) }
        } catch is CancellationError {
            return
        } catch {
            if chat == nil { loadError = error.localizedDescription }
        }
    }

    private func show(_ chat: Chat) {
        self.chat = chat
        guard let latest = chat.sessions?.last, latest.id != stream?.id else { return }
        stream?.stop()
        stream = SessionStream(id: latest.id, session: latest, api: api)
        if isActive { stream?.start() }
    }

    // MARK: Commands

    /// Returns whether the message was accepted, so the words can be given back if not.
    func send(_ text: String) async -> Bool {
        do {
            show(try await api.sendMessage(text, chat: id))
            return true
        } catch {
            errorMessage = error.localizedDescription
            return false
        }
    }

    func change(_ change: ChatChange) async { await perform { try await $0.updateChat($1, change) } }
    func remember(_ text: String) async { await perform { try await $0.addNote(text, chat: $1) } }
    func forget(_ note: ChatNote) async { await perform { try await $0.deleteNote(note.id, chat: $1) } }

    private func perform(_ work: (APIClient, String) async throws -> Void) async {
        do {
            try await work(api, id)
        } catch {
            errorMessage = error.localizedDescription
        }
        await refresh()
    }
}
