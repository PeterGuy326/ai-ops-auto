# AI Native 团队的基本原则

常见的问题是「AI Native 团队长什么样」。下面是一组带偏向性的原则，不是行业标准，也不保证任何团队照抄就能变成 AI Native。它描述的是设计产品、组织研发和衡量团队时默认选哪一边。

| 原则 | 含义 |
|---|---|
| **Go First** | 生产服务和基础设施优先考虑 Go，减少不必要的框架与中间件。 |
| **Agent First** | 设计产品时，首先考虑能否由 Agent 自主完成用户任务。 |
| **API First** | 所有重要系统能力都应该可以被程序和 Agent 调用。 |
| **AI Coding First** | 研发默认使用 Coding Agent，工程师负责架构、决策和验收。 |
| **Eval Driven** | 通过真实任务、可量化指标和自动化评测驱动产品改进。 |
| **Context Driven** | 将上下文、知识、记忆和 Skills 作为长期维护的工程资产。 |
| **Autonomous Execution** | 支持 Agent 独立完成跨系统、长时间、多步骤任务。 |
| **Continuous Learning** | 从实际运行中的成功、失败和人工反馈持续积累经验。 |
| **Small Team** | 减少组织层级和岗位之间的沟通成本。 |
| **Outcome Driven** | 以最终业务结果衡量团队价值，而非代码量和投入人力。 |

## 这十条在 ai-ops-auto 里对应什么

这份仓库没有宣称自己是 AI Native 团队范本。下面只是把原则和仓库里已存在的东西逐条对齐，方便对照，不把目标写成已交付能力。

| 原则 | 仓库里的落点 | 边界 |
|---|---|---|
| Agent First | [Agent contract v1](agent-contract.md)：Python/HTTP/CLI 十操作，本地 stdio MCP 暴露 7 个 Agent 工具；Agent 可提计划、查状态、采指标、做复盘 | 发布这类不可逆操作仍由独立 human principal 审批，Agent 不能自签 |
| API First | 同一套 service 驱动 CLI、`/v1` HTTP 路由和 MCP bridge；Pydantic DTO 与幂等账本 | 旧 `X-API-Key` 是兼容管理面，不交给 Agent |
| AI Coding First | 贡献流程要求跑测试、lint、前端构建并附验证表，见 [CONTRIBUTING.md](../CONTRIBUTING.md) | 仓库不记录团队日常用哪个 Coding Agent，无法从代码证明 |
| Eval Driven | 单元测试、mock 集成、`ai-ops demo` 合成链路与 GitHub CI 门禁；平台成熟度按证据分级，见[平台能力矩阵](platform-capabilities.md) | 合成链路不代表真实平台发布证据 |
| Context Driven | [内容路线](editorial-line.md)、[文风配置](styles/fengji-v1.json)、[参考库](reference-library.md)、个人语料与按周蒸馏的 `peter-voice.json` / `taste-*.json` / `topic-priority.json`，见[个人 IM 与画像](personal-im-profile.md) | 蒸馏产物有版本，但跨周效果仍需实际使用验证 |
| Autonomous Execution | 持久化 `PublishJob` 与 1h/24h/7d 指标任务、重启恢复、原子 claim、fencing lease、有界重试 | 无人值守 SaaS 不是当前形态；缺少真实 post identity/collector 时不伪造数据 |
| Continuous Learning | 发布后按同账号、同平台、同观察窗口复盘，产出下一篇实验，见[指标反馈 SOP](metrics-feedback-sop.md) | 评论采集与自动实验闭环仍属目标能力 |
| Small Team | 仓库面向小团队和个人创作者运营多个账号，工作台、审批和留痕集中在一处 | 组织层级不在仓库范围内，不做承诺 |
| Outcome Driven | 以可审稿件、发布回执、指标和复盘为产物；[Roadmap](roadmap.md) 用退出条件和证据判断阶段 | 不以平台接入数量或代码量作为成功指标 |
| Go First | 本仓库是 Python 后端加 React 前端，没有 Go 服务 | 这一条与本仓库现状不一致，不代表项目计划迁移 |

最后一条顺带说明这组原则的「偏向性」：它是某些团队的选择，不是唯一答案。用哪几条、放弃哪几条，应该回到自己的约束里判断。

## 和采集优先的关系

[采集优先：把整理留给按需检索的 AI](capture-first-knowledge.md) 偏重个人输入侧的最小化：只保存原文，按需检索。本文的十条偏重产品与团队的设计取舍，其中 Agent First、API First、Context Driven、Outcome Driven 与仓库现有实现可以直接对上。两者共同的前提是：把上下文和入口留给 Agent，人只在需要判断和承担结果的地方出现。
