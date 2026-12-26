import Foundation

struct ServerProfile: Codable, Identifiable, Hashable, Sendable {
    var id = UUID()
    var name: String
    var baseURL: URL
    var token: String

    /// Pages of the web console, which can follow the address when someone copies it from a browser.
    private static let pages: Set<String> = ["api", "chats", "sessions", "agents", "schedules", "metrics", "evals"]

    /// Accepts the access link the server prints (`http://host:8787/?token=…`), or an address on its own.
    /// A path in front of the server, such as `/computer` on an agentd node, is kept.
    static func parse(_ input: String, token explicitToken: String = "") -> ServerProfile? {
        var text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        let hadScheme = text.contains("://")
        if !hadScheme { text = "http://" + text }
        guard var parts = URLComponents(string: text),
              let scheme = parts.scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = parts.host, !host.isEmpty else { return nil }
        let linkToken = parts.queryItems?.first(where: { $0.name == "token" })?.value ?? ""
        if !hadScheme, parts.port == nil { parts.port = 8787 }
        parts.scheme = scheme
        let prefix = parts.path.split(separator: "/").prefix { !pages.contains(String($0)) }
        parts.path = prefix.map { "/" + $0 }.joined()
        parts.query = nil
        parts.fragment = nil
        parts.user = nil
        parts.password = nil
        guard let url = parts.url else { return nil }
        let typed = explicitToken.trimmingCharacters(in: .whitespacesAndNewlines)
        return ServerProfile(name: host, baseURL: url, token: typed.isEmpty ? linkToken : typed)
    }

    func url(_ path: String, query: [URLQueryItem] = [], webSocket: Bool = false) -> URL {
        var parts = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) ?? URLComponents()
        parts.path += path
        parts.queryItems = query.isEmpty ? nil : query
        if webSocket { parts.scheme = parts.scheme == "https" ? "wss" : "ws" }
        return parts.url ?? baseURL
    }

    /// Plain HTTP to something that is neither on a private network nor on a tailnet: the token,
    /// the screen and everything typed would be readable on the way.
    var isExposed: Bool {
        guard baseURL.scheme == "http", let host = baseURL.host?.lowercased() else { return false }
        return !Self.isPrivate(host)
    }

    static func isPrivate(_ host: String) -> Bool {
        let octets = host.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        if octets.count == 4, host.filter({ $0 == "." }).count == 3 {
            switch (octets[0], octets[1]) {
            case (10, _), (127, _), (192, 168), (169, 254): return true
            case (172, 16...31): return true
            case (100, 64...127): return true  // Tailscale
            default: return false
            }
        }
        if host.contains(":") {
            let address = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            return address == "::1" || address.hasPrefix("fc") || address.hasPrefix("fd") || address.hasPrefix("fe80")
        }
        return !host.contains(".") || host.hasSuffix(".local") || host.hasSuffix(".ts.net")
            || host.hasSuffix(".lan") || host.hasSuffix(".home.arpa") || host.hasSuffix(".internal")
    }
}
