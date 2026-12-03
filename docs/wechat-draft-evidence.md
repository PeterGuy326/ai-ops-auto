# 公众号原图、草稿验收与发表回填

## 准备排版包

素材库和 MCP 继续使用带图 Markdown 导入。新闻流水线稿件仍须通过当前内容路线审核，再走既有发布审批。离线排版包可用于作者已审阅的校样，运行脚本前需明确稿件、目标公众号和交付范围。

```sh
python scripts/render_wechat_draft.py reviewed.md --cover cover.jpg \
  --captions sources.json --out local-proof
```

使用稿件目录内的 PNG 或 JPEG 相对路径。每张图的下一段使用斜体来源说明，或由 `sources.json` 用配图相对路径提供来源。图注应写清原始截图、本机复跑、公开代码、AI 生成或作者整理。正文直接展示原图，排版包保留原始文件字节。已有横版封面可显式加 `--fit-cover`，得到保留完整原画的 900×900 封面。原稿与原图保留在原处。

把实际运行输出、发送人已匿名的群聊记录或代码片段渲染为证据图：

```sh
python scripts/render_wechat_evidence.py captured.txt --kind cli \
  --provenance '本机命令及版本' --svg run.svg --png run.png
```

群聊使用 `--kind chat`，输入为 `[{"time":"10:20","sender":"…","text":"…"}]`。代码文件使用 `--kind code`。可用 `--redact-file` 提供逐行隐私词，发出前检查文字和画面，确认删除了私有路径、群名和其他可识别信息。生成 PNG 使用本机 `svg2png`，只需 SVG 时可省略 `--png`。

## 草稿回执

```sh
python scripts/push_wechat_draft.py local-proof --confirm-draft \
  --profile-base /path/to/approved/easel-profiles --account '后台显示的账号名称' \
  --receipt ./draft-receipt.json
```

此命令只用于已经批准建草稿的账号和稿件。工作台的 Easel 适配器仍默认关闭，由账号加密凭据的 `easel_account_name` 绑定后台显示名称，`easel_profile_base` 可选择 Easel 的账号会话目录。脚本逐张上传，确认微信素材 URL 后才允许一次草稿创建。记录独立素材数和正文图片出现次数，同一张图在正文重复引用时只上传一次。回读使用返回的草稿 ID，核对标题、摘要、正文、封面和有序图地址。只保留数量、校验结果和草稿 ID。

`draft_only` 表示草稿回读通过。读取不符会保留原草稿 ID，以便核对。缺少提交回执时到原账号草稿箱核验。相同的本地回执文件会阻止重复提交。只有确认没有创建草稿后才能安排新尝试。程序不调用草稿删除接口。

## 已发表证据

持有单独的项目与账号发表权限时，MCP 官方通道使用 `stable_token`、永久封面素材、`media/uploadimg`、`draft/add`、`draft/get`、`freepublish/submit` 和 `freepublish/get` 完成发表及对账。带图稿只有草稿回读确认后才调用发表。账号须具有相应接口权限，AppID、AppSecret 和部署出口 IP 白名单须在授权环境下配置。发表为可访问文章，群发另属公众号后台操作。 [微信发表接口](https://developers.weixin.qq.com/doc/subscription/api/public/api_freepublish_submit.html)

`publish_id` 只表明微信受理。官方回查确认状态并给出公开文章链接后，才形成公开回执。对不明状态查询原任务，勿重新提交。

后台人工发表后，如果有原稿任务，在 `POST /jobs/{job_id}/observations` 附加 `visibility=public`、公开文章 URL 和核验说明。原草稿回执会保留。旧稿可通过 `POST /accounts/{account_id}/import-published` 回填 `title`、`platform_url` 及可选的文章 ID、发表时间和正文。后台编辑链接不能作为公开证据。公开 URL 只保留文章标识参数，重复导入复用同账号的已发表记录。

## 本次核验范围

以 `cbda4c3d8979f48ef1c2339dd18c0b645f6e99b0` 为基线，包含 `a8393a7b1` 的本机 Markdown 配图导入与公众号 MCP 发表。使用已审阅的《我做了个群答疑机器人，让钉仔先查资料再开口》及九张源图，在本机受控替身完成排版、逐图上传、提交和回读。900×900 封面由原暖色横版完整适配。替身返回 9 个素材 URL，9 个正文图位依次匹配，标题、摘要、正文和封面校验通过。真实校样和后台截图留在授权设备。

已有后台验收截图显示暖色封面与同名正式草稿，九图是先前回读的记录。本次未重新连真实后台，未做真实素材上传、草稿写入、API 权限探活、发表、公开 URL 回读和回填。真实发表证据须在授权发表之后另取，已有草稿和受控回归均不能代替该证据。
