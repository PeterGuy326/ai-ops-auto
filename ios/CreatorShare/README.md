# iOS「存到平台」

支持 iOS 16 及以上。内容来自当前分享面板提供的链接或文字。来源名称从链接域名推断，可在分享时修正；标题和预览图仅在来源应用提供时读取。纯图片或视频依旧走百度网盘相册备份。设置页和分享扩展通过设备钥匙串共享配置。

## 构建

macOS 环境安装 Xcode 和 XcodeGen，在此目录运行。

```sh
xcodegen generate
xcodebuild -project CreatorShare.xcodeproj -scheme CreatorShare \
  -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build
```

真机安装时，在 `project.yml` 中设置自己的两个 Bundle ID 和唯一 `APP_GROUP_ID`。使用同一 Apple Developer Team 为 App 与 Share Extension 签名并启用此 App Group。重新生成工程后通过 Xcode 安装到 iPhone。

## 服务授权和分享

1. 服务侧运行 `ai-ops gen-principal-token`，在 `AGENT_PRINCIPALS` 保存独立的设备身份。设为 `type: human`，权限只给 `im:inbound:ios`。替换设备时撤除旧哈希。
2. 在 App 配置 iPhone 可访问的工作台 HTTPS 基址和对应令牌。内网入口需要能被 iPhone 信任的 TLS 证书。App 会使用基址下的 `/api/im/inbound`。服务有反向代理时允许至少 256 KiB 的 JSON 请求体。
3. 打开 Safari 或任何可分享链接、文字的 App，选择「分享 → 存到平台」。为链接选择品味库，为本人写的文字选择语料库。可写一句话理由，授权后点「保存」。只在收到归档回执后结束。
4. 若网络中断，在同一分享面板内重试同一内容。服务使用该次分享的 UUID 幂等归档。关闭面板再开启会创建一次新的分享。

仓库的 iOS 工作流只构建无签名模拟器产物。真机上还需验收宿主 App 的实测分享输入、App Group 钥匙串和手机到内网的 HTTPS。
