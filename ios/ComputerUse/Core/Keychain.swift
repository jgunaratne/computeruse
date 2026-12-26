import Foundation
import LocalAuthentication
import Security

enum KeychainError: LocalizedError {
    case cancelled
    case needsPasscode
    case failed(OSStatus)

    var errorDescription: String? {
        switch self {
        case .cancelled: return "Unlocking was cancelled."
        case .needsPasscode: return "Set a passcode on this iPhone to save sign-ins."
        case .failed(let status):
            return SecCopyErrorMessageString(status, nil) as String? ?? "Keychain error \(status)."
        }
    }
}

/// Paired servers and their tokens. Stays on this device and out of backups to other devices.
enum ServerStore {
    private static let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "com.gunaratne.ComputerUse.servers",
        kSecAttrAccount as String: "servers",
    ]

    static func load() -> [ServerProfile] {
        var request = query
        request[kSecReturnData as String] = true
        var result: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &result) == errSecSuccess, let data = result as? Data else {
            return []
        }
        return (try? JSONDecoder().decode([ServerProfile].self, from: data)) ?? []
    }

    static func save(_ servers: [ServerProfile]) {
        guard let data = try? JSONEncoder().encode(servers) else { return }
        let changes = [kSecValueData as String: data]
        if SecItemUpdate(query as CFDictionary, changes as CFDictionary) == errSecItemNotFound {
            var item = query
            item[kSecValueData as String] = data
            item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            SecItemAdd(item as CFDictionary, nil)
        }
    }
}

struct SavedSignIn: Codable, Identifiable, Equatable, Sendable {
    var id = UUID()
    var label: String
    var username: String
    var password: String
}

/// Sign-ins for Quick Fill. The keychain itself demands Face ID, Touch ID or the passcode to read them.
enum SignInVault {
    private static let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "com.gunaratne.ComputerUse.signins",
        kSecAttrAccount as String: "signins",
    ]

    /// Shows the system unlock prompt, so it runs off the main thread.
    static func unlock() async throws -> [SavedSignIn] {
        try await Task.detached(priority: .userInitiated) {
            let context = LAContext()
            context.localizedReason = "Unlock your saved sign-ins"
            var request = query
            request[kSecReturnData as String] = true
            request[kSecUseAuthenticationContext as String] = context
            var result: CFTypeRef?
            let status = SecItemCopyMatching(request as CFDictionary, &result)
            switch status {
            case errSecSuccess:
                guard let data = result as? Data else { return [] }
                return try JSONDecoder().decode([SavedSignIn].self, from: data)
            case errSecItemNotFound:
                return []
            case errSecUserCanceled, errSecAuthFailed:
                throw KeychainError.cancelled
            default:
                throw KeychainError.failed(status)
            }
        }.value
    }

    /// Replaces the whole vault. Call only with a list that came from `unlock()`.
    static func save(_ items: [SavedSignIn]) throws {
        let data = try JSONEncoder().encode(items)
        guard LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil),
              let access = SecAccessControlCreateWithFlags(
                nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, .userPresence, nil) else {
            throw KeychainError.needsPasscode
        }
        SecItemDelete(query as CFDictionary)
        if items.isEmpty { return }
        var item = query
        item[kSecValueData as String] = data
        item[kSecAttrAccessControl as String] = access
        let status = SecItemAdd(item as CFDictionary, nil)
        if status != errSecSuccess { throw KeychainError.failed(status) }
    }
}
