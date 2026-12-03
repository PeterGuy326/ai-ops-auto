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

`POST /api/im/send` 的字段为 `channel`、`to`、`text`、可选的 `context_tag` 和 UUID `request_id`。客户端应保留 `request_id`，重新提交同样内容只返回原记录。工作台先显示确认，再点击发送。回执只认平台消息 ID。超时、未落回执、只有 DWS 任务号时，需人工核对平台。企微自建应用 API 面向企业成员，若要向微信外部联系人发消息需单独取得腾讯官方允许的具体接入能力和对应账号授权。

## 助手接收

现有飞书「基建素材助手」及其他飞书角色的部署和鉴权保持原样。`POST /api/im/inbound` 对专用 Bearer 身份启用统一个人入口，沿用原来 X-API-Key 的部署走既有参考库入口。其他助手的受控桥接进程校验平台签名后，仅向统一入口提交作者主动发给该助手的事件。部署端按通道颁发单独的 `type=service` 身份和 `im:inbound:dingtalk`、`im:inbound:feishu` 或 `im:inbound:wecom` 权限，然后在 `IM_ASSISTANT_OWNERS` 设定各通道的作者稳定 ID。平台回调凭据只能保存在对应桥接进程。

助手提交 `channel`、`sender`、`event_id`、`text`，可附带带时区的 ISO 8601 `occurred_at`。系统按通道、作者、事件号去重。链接自动归档为收藏，普通文本自动归为笔记。文稿、审核和发布仍由作者发起。
