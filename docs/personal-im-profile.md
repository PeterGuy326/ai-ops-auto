# 个人 IM 与画像

## 配置发送

在 ai-ops 服务账号下配置以下文件和官方工具。每个收件人都由作者显式授权。

| 通道 | 配置 | 收件人 |
| --- | --- | --- |
| 钉钉 | `IM_DINGTALK_PROFILE` 指向已授权的 DWS 组织；使用文本快捷命令 | 已确认可唯一解析的姓名或花名；群使用 openConversationId |
| 飞书 | `IM_FEISHU_PROFILE` 指向授权发言的 lark-cli 用户身份 | 用户 open_id 或群 chat_id |
| 企微 | `WECOM_CORP_ID`、`WECOM_SECRET`、`WECOM_AGENT_ID` 指向可信 IP 可访问的已授权自建应用 | 应用可见范围内的单一企业成员 userid |

`IM_TARGETS` 示例使用虚构 ID。

```dotenv
IM_TARGETS=[{"channel":"feishu","name":"隔离测试","recipient":"oc_example","kind":"group"}]
```

工作台需要现有管理员会话与 CSRF。API 调用需要 `AGENT_PRINCIPALS` 中 `type=human` 的 Bearer 身份，分配 `im:send` 或 `im:read`。签发和保存哈希的方式见 [Agent contract](agent-contract.md)。本机 CLI 接受操作者确认，`--confirm` 表示已核对本次通道、收件人和内容。

```sh
ai-ops im status
ai-ops im send --channel feishu --to '隔离测试' --text '测试环境的消息'
```

`POST /api/im/send` 的字段为 `channel`、`to`、`text`、可选的 `context_tag` 和 UUID `request_id`。客户端应保留 `request_id`，重新提交同样内容只返回原记录。工作台先显示确认，再点击发送。回执只认平台消息 ID。钉钉返回任务号时只查询一次该任务的投递状态。仍无平台回执、超时或未完成落库时需人工核对平台。企微自建应用 API 面向企业成员，若要向微信外部联系人发消息需单独取得腾讯官方允许的具体接入能力和对应账号授权。

## 助手接收

现有飞书「基建素材助手」及其他飞书角色的部署和鉴权保持原样。`POST /api/im/inbound` 对专用 Bearer 身份启用统一个人入口，沿用原来 X-API-Key 的部署走既有参考库入口。其他助手的受控桥接进程校验平台签名后，仅向统一入口提交作者主动发给该助手的事件。部署端按通道颁发单独的 `type=service` 身份和 `im:inbound:dingtalk`、`im:inbound:feishu` 或 `im:inbound:wecom` 权限，然后在 `IM_ASSISTANT_OWNERS` 设定各通道的作者稳定 ID。平台回调凭据只能保存在对应桥接进程。

助手提交 `channel`、`sender`、`event_id`、`text`，可附带带时区的 ISO 8601 `occurred_at`。系统按通道、作者、事件号去重。链接自动归档为收藏，普通文本自动归为笔记。文稿、审核和发布仍由作者发起。

## 三库与周蒸馏

- 素材库复用 `ai-ops materials sync` 的已下载登记，显示拍摄时间及来源。网盘同步、相册目录授权、配额管理及剪辑见 [百度网盘素材同步 SOP](topics/百度网盘素材同步-SOP.md)。
- 语料库采集作者主动发送的文本、给专用助手写的笔记及分享时明确声明本人创作的评论。失败的主动发送仍是作者文本。
- 品味库采集作者主动分享或收藏的内容及动作。专用飞书库若只接收此作者，设置 `PROFILE_FEISHU_REFERENCE_OWNER` 为其 open_id，画像只读已有参考库中通过该私聊机器人收件的记录及已有快照。B 站、知乎和头条可导入所有者授权的数据，保持动作、原 ID、来源和时间。GitHub Star 可按账号读取公开记录。登录态下可见的私库不会归档。

```sh
ai-ops profile collect-github --owner author-login
ai-ops profile import-taste actions.json --platform zhihu --owner author-id --authorized
ai-ops profile distill --since 2026-11-23T00:00:00+08:00 --until 2026-11-30T00:00:00+08:00
ai-ops profile status
```

导入文件为 JSON 列表。每项包含 `id`、`action`（`collect`、`like`、`repost`）、带时区的 `occurred_at`、`url`、`title`，可附带 `author` 和 `topics`。无网络的测试可使用同格式的授权替身。知乎、B 站和头条的实时拉取依赖各自审核与官方账号能力。

默认蒸馏到当日 UTC 零点之前的七天，显式传入边界可按当地周历执行。生成的 `peter-voice.json`、按作者分组的 `taste-*.json` 和 `topic-priority.json` 保存在 `DATA_DIR/personal-profile/styles/<版本>/`。每次产物按内容版本保留。含 `modes` 的文件兼容 `ai-ops news ... --style` 读入。工作台显示相邻时间窗的条目增量。本地调度可按周调用上述命令，定时任务须在实际主机设置。

## iOS 分享

安装及设备授权见 [iOS 分享扩展](../ios/CreatorShare/README.md)。链接归品味库，用户明确确认本人写的文本归语料库。服务器在同一事务记录分享原始数据和投影，用分享 UUID 识别重试。

专用入站中的分享链接可由参考库已有的公开网页读取器补充正文、作者、封面链接和段落结构。安装参考库后设置 `PROFILE_PUBLIC_SNAPSHOTS=true`，或运行 `ai-ops profile capture` 补处理。登录验证页、仅 App 可见内容或无可读正文的链接保留原始归档并标为不可读。网页快照不会下载视频或提取画面帧。
