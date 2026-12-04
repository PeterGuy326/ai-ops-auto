import SwiftUI
import UniformTypeIdentifiers
import UIKit

private struct ShareInput {
    var url: URL?
    var text = ""
    var title: String?
    var image: UIImage?

    var source: String? {
        guard let host = url?.host?.lowercased() else { return nil }
        let platforms = [
            ("mp.weixin.qq.com", "微信公众号"), ("channels.weixin.qq.com", "微信视频号"),
            ("douyin.com", "抖音"), ("xiaohongshu.com", "小红书"), ("xhslink.com", "小红书"),
            ("bilibili.com", "B 站"), ("b23.tv", "B 站"), ("zhihu.com", "知乎"), ("toutiao.com", "今日头条")
        ]
        return platforms.first { host == $0.0 || host.hasSuffix("." + $0.0) }?.1 ?? host
    }

    static func read(_ context: NSExtensionContext?) async -> ShareInput {
        var result = ShareInput()
        let items = (context?.inputItems as? [NSExtensionItem] ?? []).prefix(5)
        for item in items {
            result.title = result.title ?? clean(item.attributedTitle?.string, count: 512)
            if result.text.isEmpty { result.text = clean(item.attributedContentText?.string, count: 3500) ?? "" }
            for provider in (item.attachments ?? []).prefix(8) {
                if result.url == nil,
                   let url = await load(provider, type: .url) as? URL,
                   let scheme = url.scheme?.lowercased(),
                   ["http", "https"].contains(scheme), url.host != nil {
                    result.url = url
                }
                if result.text.isEmpty, let text = await load(provider, type: .plainText) as? String {
                    result.text = clean(text, count: 3500) ?? ""
                }
                if result.image == nil {
                    result.image = await preview(provider)
                }
            }
        }
        if result.url == nil {
            let pattern = #"https?://[^\s<>“”"\u3000，。！？、]+"#
            if let match = result.text.range(of: pattern, options: [.regularExpression, .caseInsensitive]) {
                result.url = URL(string: String(result.text[match]).trimmingCharacters(in: CharacterSet(charactersIn: "),.!]")))
            }
        }
        return result
    }

    static func clean(_ text: String?, count: Int) -> String? {
        guard let value = text?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else { return nil }
        return String(value.prefix(count))
    }

    static func load(_ provider: NSItemProvider, type: UTType) async -> NSSecureCoding? {
        guard provider.hasItemConformingToTypeIdentifier(type.identifier) else { return nil }
        return await withCheckedContinuation { continuation in
            provider.loadItem(forTypeIdentifier: type.identifier, options: nil) { value, _ in
                continuation.resume(returning: value)
            }
        }
    }

    static func preview(_ provider: NSItemProvider) async -> UIImage? {
        await withCheckedContinuation { continuation in
            provider.loadPreviewImage(options: nil) { value, _ in
                continuation.resume(returning: value as? UIImage)
            }
        }
    }

    @MainActor var jpeg: String? {
        guard let image, image.size.width > 0, image.size.height > 0 else { return nil }
        let scale = min(1, 640 / max(image.size.width, image.size.height))
        let size = CGSize(width: image.size.width * scale, height: image.size.height * scale)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let thumbnail = UIGraphicsImageRenderer(size: size, format: format).jpegData(withCompressionQuality: 0.68) { _ in
            image.draw(in: CGRect(origin: .zero, size: size))
        }
        return thumbnail.count <= 160 * 1024 ? thumbnail.base64EncodedString() : nil
    }
}

final class ShareViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        let controller = UIHostingController(rootView: ShareForm(context: extensionContext))
        addChild(controller)
        controller.view.frame = view.bounds
        controller.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        view.addSubview(controller.view)
        controller.didMove(toParent: self)
    }
}

private struct ShareForm: View {
    let context: NSExtensionContext?
    @State private var input: ShareInput?
    @State private var destination: Destination?
    @State private var title = ""
    @State private var source = ""
    @State private var reason = ""
    @State private var accepted = false
    @State private var isOwn = false
    @State private var busy = false
    @State private var error = ""
    @State private var previous: SharePayload?

    var body: some View {
        NavigationStack {
            Form {
                if let input {
                    Picker("保存位置", selection: $destination) {
                        Text("请选择").tag(Destination?.none)
                        if input.url != nil { Text(Destination.taste.label).tag(Optional(Destination.taste)) }
                        if !input.text.isEmpty { Text(Destination.corpus.label).tag(Optional(Destination.corpus)) }
                    }
                    if input.url == nil && input.text.isEmpty { Text("当前内容没有可保存的链接或文字。") }
                    if let url = input.url { Text(url.absoluteString).font(.footnote).lineLimit(3) }
                    if destination == .taste {
                        TextField("标题（可选）", text: $title)
                        TextField("来源（可选）", text: $source)
                        if let image = input.image {
                            Image(uiImage: image).resizable().scaledToFit().frame(maxHeight: 140)
                                .accessibilityLabel("来源应用提供的预览")
                        }
                    }
                    if destination == .corpus {
                        Text(input.text).lineLimit(5)
                        Toggle("确认这是我本人写的文字", isOn: $isOwn)
                    }
                    if destination != nil {
                        TextField("一句话理由（可选）", text: $reason)
                        Toggle("授权将选中内容保存到已配置的平台", isOn: $accepted)
                    }
                } else {
                    ProgressView("读取当前分享")
                }

                if !error.isEmpty { Text(error).foregroundStyle(.red) }
                if busy { ProgressView("等待平台归档回执") }
            }
            .disabled(busy)
            .navigationTitle("存到平台")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { context?.completeRequest(returningItems: nil, completionHandler: nil) }
                        .disabled(busy)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") { Task { await save() } }
                        .disabled(busy || destination == nil || !accepted || (destination == .corpus && !isOwn))
                }
            }
        }
        .task {
            let item = await ShareInput.read(context)
            input = item
            title = item.title ?? ""
            source = item.source ?? ""
        }
    }

    @MainActor private func save() async {
        guard !busy, accepted, let input, let destination else { return }
        let cover = destination == .taste ? input.jpeg : nil
        let body = SharePayload(
            share_id: UUID(), target: destination, url: input.url?.absoluteString,
            title: ShareInput.clean(title, count: 512), source_app: ShareInput.clean(source, count: 160),
            reason: ShareInput.clean(reason, count: 400), cover_jpeg: cover,
            text: destination == .corpus ? input.text : nil, own_text: destination == .corpus && isOwn
        )
        let payload: SharePayload
        if let previous, previous.target == body.target, previous.url == body.url,
           previous.title == body.title, previous.source_app == body.source_app,
           previous.reason == body.reason, previous.cover_jpeg == body.cover_jpeg,
           previous.text == body.text, previous.own_text == body.own_text {
            payload = previous
        } else {
            payload = body
        }
        previous = payload
        busy = true
        error = ""
        defer { busy = false }
        do {
            try await ShareClient.submit(payload, credentials: ShareVault.load())
            context?.completeRequest(returningItems: nil, completionHandler: nil)
        } catch let failure as ShareFailure {
            error = failure.localizedDescription
        } catch {
            self.error = "未获得归档回执。可重新提交本次分享。"
        }
    }
}
