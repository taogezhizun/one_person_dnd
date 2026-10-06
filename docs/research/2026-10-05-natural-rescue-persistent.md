# 持久数据库自然救助支线

本批使用保留的真实隔离数据库与整批70请求账本。初次运行到30次请求停止，等待修复已知审批记录引用的过严校验后，只从同一DB、同一attempt继续；不重建剧情，也不重新执行已完成回合。

## 首段证据

- 原始首段报告：[2026-10-05-natural-rescue-persistent-before-resume.json](2026-10-05-natural-rescue-persistent-before-resume.json)。运行报告持续写入 [2026-10-05-natural-rescue-persistent.json](2026-10-05-natural-rescue-persistent.json)。真实DB位于 ignored `.one_person_dnd/playtests/natural-rescue-persistent-20261005/synthetic.sqlite3`，同目录 `progress.json` 保存状态与共享预算。
- 官方私人 `api.deepseek.com`，原profile不改，World/Narrator requested `deepseek-chat`，Judge requested `deepseek-flash` thinking high、输出floor16384；实际响应均 `deepseek-flash`，记录了finish_reason。与先前已销毁TemporaryDirectory的两批报告分开，不冒称旧批次能恢复。
- 首段9回合发布、第10回合停止：30次逻辑调用、30次HTTP，252985 prompt tokens、46463 completion tokens。第6回合用了叙事修复及复核，其他已发布回合没有修复。请求上限按整批计，不因进程重启重新获得70次。

两个固定失败后，玩家转问助手获得可行动的医务点路线；绷带申请→批准入卡→下一回合使用→批准移除完整通过。玩家确认自定义野狗遭遇，两轮短剑命中、药水消耗后胜利，HP8→11、药水1→0；角色卡在每回合审批前不变。随后真实叙事完成送医交接，DM提出关闭独立救助thread2，经玩家实际HTTP批准后closed；迟归渔船thread1保留open，没有假称渔船通关。

Judge在第6回合有效识别MEMORY把已批准绷带消耗继续记为“待确认”，要求修正后复核通过。没有把消耗物品恢复进卡。这是实际纠错证据，但一例不能推导总体可靠率。对应Judge约29.6秒、复核约13.1秒，等待成本需与边界改善一起报告。

战斗是脚本为覆盖机制而主动确认的custom遭遇，不是NPC人为阻止送医：观察叙事明确野狗不挡后巷路线，助手能带伤者去医务点。普通玩家可直接护送，不必先攻击野狗。固定战斗骰仅证明结算和审批，不是随机战斗平衡验收。

## 首次停止原因

handover的WorldRuling引用当前thread2、接受过的turn8和真实审批记录proposal7。proposal7状态为`approval_audit`；运行时`_ruling_ids`允许接受叙事引用，却拒绝真实审批审计引用，因此`semantic_invalid_output`停止。JSON完整、finish_reason=stop，不是截断或字段类型错误，也没有触发格式恢复。

此次basis是引用，不等于把审批记录升级为世界权威；内容仍以当前thread2的closed状态为准，不能把这次过严代码阻塞归咎为模型编造新状态。修复应让已知来源可引用并保留status层级，仍拒绝未知id和伪造证据；不能反过来把UI审批误写成NPC批准。

首段尚未抵达报酬、里程碑升级和snapshot/restore步骤，最终level1、gold10。不能把已关闭支线直接计为已完成成长。续跑后应分段记录版本、调用数与是否真正应用成长/恢复。

## 恢复合同

`--work-dir`限定在ignored `.one_person_dnd/playtests/<run>`，拒绝SQLite、WAL/SHM/journal、进度/账本/临时文件的symlink和hardlink，以批次flock拒绝并发。进度原子替换、调用前保存逻辑/实际HTTP计数，Judge clone共享预算。`--resume`必须同时有真实SQLite和进度账本，验证唯一campaign身份和角色fingerprint，不接受报告重建数据库。

成功行动从步骤checkpoint读取；未完成行动沿用原attempt交给生产durable runner，只继续失败阶段。一次性配置、遭遇、里程碑和快照检查数据库状态，防重复开启战斗/升级。假模型测试已覆盖真实关闭连接再恢复、冻结战斗不重掷、成长后失败不重复领取、累计quota不重置、CLI工作目录保留与链接拒绝。当前完整520项测试及compile通过；不承诺任意崩溃与外部操作的exactly-once。

## 同库续跑结果与版本边界

主代理确认v8引用合同和2个定向Judge校准后，仅用同一工作目录的`--resume`从累计30次调用继续。最终累计44次逻辑调用、44次HTTP（新增14次），479083 prompt tokens、77745 completion tokens；13个不同回合，不重放之前9个成功回合。第10回合沿用同一attempt，生产runner继续失败阶段。9个已发布回合属于v7，续跑的4个回合属于v8；这不是v8完整章从零验收。首段报告仍完整保留，真实DB与进度账本仍在ignored目录。

续跑handover的Judge将“助手确认骨头未断、为扭伤”的MEMORY从客观已观察改为NPC声称，叙事引语和已安顿伤者的事实保留，经一次叙事修复和复核发布。全批共两次叙事修复，不宜由此推导三Agent总体可靠率。

实际成长面板选取已关闭救助thread2，经`/character/advancement/request`与实际审批路由更新：level1→2、maxHP11→18（已确认d10固定6加CON1）、当前HP仍11、生命骰上限/剩余1→2。药水保持0，手填短剑攻击加值保持5，领取ledger仅1条；渔船thread1仍open。实际快照恢复后角色与全部叙事精确一致、pending清空；额外第13回合被快照回退，恢复后的持久历史为12回合。探索失败→改策略→物品入卡与消耗→战斗→送医支线结案→明确里程碑成长→存档回退的基础循环成立，但下述报酬错误意味着不能宣称所有数值语义验收通过。

## 已确认的货币错账

reward叙事明确医务助手只给一枚铜币，实际`STATE_DELTA`却写`party[0].gold=11`，金币10→11。World只允许有依据小额报酬，Judge仍pass；脚本的模拟玩家策略只检查金币变化在0–10范围，缺少面额一致性检查，于是经真实审批把错账写入角色。这是原始模型输出、Judge漏检和模拟审批策略共同未拦住的真实缺陷，不是合法换币，也不是待审即已应用的混淆。原JSON和DB不改写、不假装修复后的金币为10；奖励数值验收不通过。

后续v9仅补一个共享角色货币合同：gold为整金币GP，铜币/银币不能按枚数1:1增加gold；不引入零钱schema或自动换币，带明确数量和面额的零钱保留在inventory。新定向铜币fixture将使用另一临时DB、一次自然领取、最多5个调用，通过生产审批验证金币仍10且仅新增1cp；它是独立新fixture，不能替代或美化本章的错账证据。

ending已自然确认送医收尾，保留渔船疑点。after_snapshot最后说“今天这一趟并没有真正走完”，指未解主线而非把救助支线重开；没有状态错误，但措辞削弱了玩家刚完成支线的收束感，应视为尚待打磨的叙事体验。自定义战斗与固定骰也仍只证明机制，不证明难度平衡、完整5E或长期游玩质量。
