import Foundation
import Security

struct ShareCredentials: Codable {
    let endpoint: URL
    let token: String
}

enum ShareFailure: LocalizedError {
    case invalidSettings, keychain, rejected(Int), invalidReceipt

    var errorDescription: String? {
        switch self {
        case .invalidSettings:
            return "请先在「存到平台」设置授权服务和设备令牌。"
        case .keychain:
            return "无法读取或保存设备凭证，请检查 App Group 签名。"
        case .rejected(let status):
            if status == 401 || status == 403 {
                return "设备未获授权。请核对分享令牌和权限。"
            }
            if status == 409 {
                return "平台拒绝重复使用该分享编号，请重新打开一次分享。"
            }
            return "保存失败（HTTP \(status)），可使用同一分享编号重试。"
        case .invalidReceipt:
            return "平台没有返回归档回执。可以重试此分享。"
        }
    }
}

enum ShareVault {
    static func credentials(base: String, token: String) throws -> ShareCredentials {
        guard let components = URLComponents(string: base.trimmingCharacters(in: .whitespacesAndNewlines)),
              components.scheme?.lowercased() == "https",
              let host = components.host, !host.isEmpty,
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              let baseURL = components.url,
              token.count >= 32, token.count <= 4096,
              token.utf8.allSatisfy({ $0 >= 0x21 && $0 <= 0x7e })
        else { throw ShareFailure.invalidSettings }
        let endpoint = baseURL.appendingPathComponent("api").appendingPathComponent("im")
            .appendingPathComponent("inbound")
        return ShareCredentials(endpoint: endpoint, token: token)
    }

    private static func query() throws -> [String: Any] {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "ShareAppGroup") as? String,
              group.hasPrefix("group.") else { throw ShareFailure.keychain }
        return [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "CreatorOpsMobileShare",
            kSecAttrAccount as String: "inbound",
            kSecAttrAccessGroup as String: group,
            kSecAttrSynchronizable as String: false,
        ]
    }

    static func save(_ credentials: ShareCredentials) throws {
        let identity = try query()
        let values: [String: Any] = [
            kSecValueData as String: try JSONEncoder().encode(credentials),
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        ]
        var status = SecItemUpdate(identity as CFDictionary, values as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(identity.merging(values) { _, value in value } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw ShareFailure.keychain }
    }

    static func load() throws -> ShareCredentials {
        var attributes = try query()
        attributes[kSecReturnData as String] = true
        attributes[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(attributes as CFDictionary, &item)
        if status == errSecItemNotFound { throw ShareFailure.invalidSettings }
        guard status == errSecSuccess, let data = item as? Data else { throw ShareFailure.keychain }
        return try JSONDecoder().decode(ShareCredentials.self, from: data)
    }

    static func remove() throws {
        let status = SecItemDelete(try query() as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw ShareFailure.keychain }
    }
}

enum Destination: String, CaseIterable, Identifiable, Codable {
    case taste, corpus
    var id: Self { self }
    var label: String { self == .taste ? "品味库 · 收藏链接" : "语料库 · 本人文字" }
}

struct SharePayload: Encodable {
    let channel = "ios"
    let share_id: UUID
    let target: Destination
    let authorized = true
    let url: String?
    let title: String?
    let source_app: String?
    let reason: String?
    let cover_jpeg: String?
    let text: String?
    let own_text: Bool
}

private struct ShareReceipt: Decodable {
    let id: String
    let status: String
    let target: Destination
    let duplicate: Bool
}

private final class RejectRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

enum ShareClient {
    static func submit(_ payload: SharePayload, credentials: ShareCredentials) async throws {
        var request = URLRequest(url: credentials.endpoint, timeoutInterval: 15)
        request.httpMethod = "POST"
        request.setValue("Bearer " + credentials.token, forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(payload)
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        let session = URLSession(configuration: configuration, delegate: RejectRedirects(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }

        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw ShareFailure.invalidReceipt }
        guard (200..<300).contains(http.statusCode) else { throw ShareFailure.rejected(http.statusCode) }
        guard let receipt = try? JSONDecoder().decode(ShareReceipt.self, from: data),
              receipt.status == "archived", receipt.target == payload.target,
              receipt.id.count == 64, receipt.id.allSatisfy({ $0.isHexDigit })
        else { throw ShareFailure.invalidReceipt }
    }
}
