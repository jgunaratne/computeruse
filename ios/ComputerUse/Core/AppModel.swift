import Foundation
import Observation

/// Paired servers and which one is in use.
@MainActor
@Observable
final class AppModel {
    private(set) var servers: [ServerProfile]
    private(set) var feed: SessionFeed?

    private static let activeKey = "activeServer"

    init() {
        servers = ServerStore.load()
        let saved = UserDefaults.standard.string(forKey: Self.activeKey)
        if let server = servers.first(where: { $0.id.uuidString == saved }) ?? servers.first {
            feed = SessionFeed(api: APIClient(server: server))
        }
    }

    var active: ServerProfile? { feed?.api.server }

    /// Verifies the address and token, then saves the server and switches to it.
    func pair(_ candidate: ServerProfile) async throws {
        try await APIClient(server: candidate).check()
        var server = candidate
        if let index = servers.firstIndex(where: { $0.baseURL == candidate.baseURL }) {
            server.id = servers[index].id
            servers[index] = server
        } else {
            servers.append(server)
        }
        ServerStore.save(servers)
        select(server)
    }

    func select(_ server: ServerProfile) {
        feed?.stop()
        feed = SessionFeed(api: APIClient(server: server))
        feed?.start()
        UserDefaults.standard.set(server.id.uuidString, forKey: Self.activeKey)
    }

    func remove(_ server: ServerProfile) {
        servers.removeAll { $0.id == server.id }
        ServerStore.save(servers)
        guard active?.id == server.id else { return }
        if let next = servers.first {
            select(next)
        } else {
            feed?.stop()
            feed = nil
        }
    }
}
