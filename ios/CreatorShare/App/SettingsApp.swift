import SwiftUI

@main
struct CreatorShareApp: App {
    var body: some Scene {
        WindowGroup { ShareSettings() }
    }
}

private struct ShareSettings: View {
    @State private var base = ""
    @State private var token = ""
    @State private var status = ""

    var body: some View {
        NavigationStack {
            Form {
                Section("平台连接") {
                    TextField("https://workbench.example", text: $base)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("设备分享令牌", text: $token)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    Button("保存连接") {
                        do {
                            try ShareVault.save(ShareVault.credentials(base: base, token: token))
                            token = ""
                            status = "连接已保存在本机钥匙串。"
                        } catch {
                            status = error.localizedDescription
                        }
                    }
                    Button("清除设备凭证", role: .destructive) {
                        do {
                            try ShareVault.remove()
                            token = ""
                            status = "此设备的分享凭证已清除。"
                        } catch {
                            status = error.localizedDescription
                        }
                    }
                }
                if !status.isEmpty { Text(status).accessibilityAddTraits(.updatesFrequently) }
            }
            .navigationTitle("存到平台")
        }
    }
}
