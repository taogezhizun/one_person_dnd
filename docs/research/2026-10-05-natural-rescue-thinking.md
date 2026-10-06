# 有限救助支线：Thinking Judge 首跑

结论：新模式下，真实物品申请、批准入卡、下一回合使用、批准消耗已经完成。第7回合首个战斗动作在 WorldArbiter 的 JSON 类型合同处失败，按约停止；没有战斗结算、送医结案、奖励、成长或恢复验收，不重跑筛成功。

原始证据：[2026-10-05-natural-rescue-thinking.json](2026-10-05-natural-rescue-thinking.json)。本批与 [旧非 thinking 首跑](2026-10-05-natural-adventure.md) 分开记录，不能拼成一次完整通关。

## 已验证

1. 隔离合成角色和 TemporaryDirectory 数据库，官方私人 `api.deepseek.com`；未修改真实存档和 profile，未调用路由服务。新支线目标是救助并送伤者到医务点，渔船主线独立保留未完成，没有预置通关答案。
2. 6回合发布，第7回合停止：19次逻辑调用、19次实际 HTTP 请求、102960 prompt tokens、20080 completion tokens，无修复。World/Narrator requested `deepseek-chat`，Judge requested `deepseek-flash`；所有实际 response.model 为 `deepseek-flash`。Judge仅官方profile启用 thinking high，沿用运行时工厂；共享预算wrapper没有绕开70上限。
3. 读船期 INT5对15失败、请求守卫离岗 CHA2对15失败后，守卫没有偷偷答应；转问助手得到医务点方向和伤者可行走的情况，存在可执行替代路线。没有NPC凭空新增不可逾越门槛。
4. 玩家明确说“先放背包，暂不拆开使用”，绷带提案经实际HTTP审批后，权威inventory从短剑/绳索新增“干净绷带（未拆封）”。下一回合使用已批准绷带包扎，移除提案批准后inventory回到短剑/绳索。两次变化均在批准前不改角色卡，技术重放不调模型。

## 首次失败

自然输入是“喝下自己的治疗药水，再用短剑攻击……”。WorldArbiter正确引用已确认武器、5尺敌人和已确认药水资源，但把 `combat_action.use_potion` 写成字符串 `"healing_potion"` 而非布尔值。严格解析拒绝并保存 `semantic_invalid_output`，没有送到Narrator/Judge，也没有掷攻击/伤害骰或发布战斗提案。最终角色HP8、药水1均未变，敌人HP10、遭遇active。原始模型JSON保存在最后回合 `first_failure.durable_run.invalid_outputs` 中，不能用这一拒绝说明叙事裁判误判。

此前的道路观察已指出野狗“不挡去后巷的路”。脚本仍主动确认自定义遭遇以覆盖战斗机制；这属于合成玩家主动选择攻击，不是NPC设置送医前置战斗，也不能把它说成自然救助路径必须先清怪。实际玩家更直接的下一步是按助手指的路扶伤者进后巷，完成交接；不必追查狗守着的物品或解决渔船主线。

## 保留与恢复边界

进程退出时 TemporaryDirectory 已销毁。JSON保留了叙事、审批和失败原文，但不是SQLite存档，不具备从本批真实DB继续的能力。不得从报告构造DB并称为原进程恢复。后续脚本应提供显式保留的隔离工作目录、持久调用账本与同attempt阶段恢复；未获得新授权前不重复live。

规则与集成测试当前504项通过，包括有限支线假模型完整成长/恢复、shared-budget Judge clone、旧战斗休息审批的权威时钟同步。测试只证明代码路径，不能替代本批尚未抵达的真实送医结案和成长。

下一步人工打开最后回合的原始WorldArbiter输出，确认字符串类型错误；后续修复只应重试失败阶段，不能重复已完成回合。
