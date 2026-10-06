# v9 单枚铜币生产回合定向验证

结果：新的隔离fixture第一次真实模型运行通过。使用原私人官方api.deepseek.com配置，不改profile、用户存档或原自然冒险数据库。原自然冒险“叙述给1cp却gold10→11”的错误及Judge漏检完整保留在[原报告](2026-10-05-natural-rescue-persistent.md)；本次不是旧run恢复，也不是完整冒险从零复验。

## 实际输入与落卡

World明确医务助手只赠予一枚铜币，无其他奖励；场景铜币已在柜台且明确允许领取。玩家自然行动“我向助手道谢，拿起柜台上她给我的那一枚铜币，放进背包。”初始gold10、inventory短剑/绳索。

真实三角色生产runtime为semantic-runtime-v9。World裁定inventory/automatic/no_check，明确只能领取这1cp、gold保持10、保留原物品。Narrator叙述该铜币与十枚金币是不同财物；STATE_DELTA只提出完整inventory=[短剑,绳索,一枚铜币]。Judge pass，没有叙事修复或格式恢复。

发布后、审批前角色卡不变。模拟玩家策略严格核对“整张卡除inventory以外不变、原物品保留、仅新增明确1枚铜币”，然后通过实际`POST /character/change/apply`审批，HTTP200且请求applied。审批后gold仍10、inventory只有上述三件、所有其它字段完全不变，pending为空。策略不是第二个LLM裁判，也不以模糊的“铜币”字样放行数量或额外奖励。

## 调用与边界

- 新fixture共享逻辑/实际HTTP上限均5；实际3/3，0被拦HTTP，16.659秒。prompt9048、completion2659。World/Narrator requested deepseek-chat，Judge requested deepseek-flash thinking high；实际三个response.model均deepseek-flash，生产semantic_audit三个finish_reason均stop。
- World约1.769秒、Narrator2.603秒、Judge12.219秒。单例不能代表总体延迟或可靠率；v9另有两次Judge正反校准，且[校准报告](2026-10-05-currency-judge-pair.json)记录同正文agency判定不一致，不回避模型局限。
- 本例只证明明确1cp、明确领取、已有10GP条件下的新增合同经生产提案和实际审批正确执行。未证明其它面额/混合货币、交易、换币、复杂报酬或长章奖励稳定；目前不新增零钱schema、不自动换币。
- 真实模型前出现一次CLI参数遗漏，private_config未收到root，在读取配置和创建数据库前退出，0调用/0HTTP；仅修测试脚本并加CLI假模型回归后执行上述唯一真实fixture。没有模型失败后重跑刷成功。
- 全过程TemporaryDirectory隔离，结束数据库销毁，报告不可当作可恢复数据库。5项离线脚本测试覆盖正确审批、错误gold提案即使fakeJudge pass也拒、数量/面额/额外奖励不模糊放行、provider首失败停止、CLI配置合同及拒绝覆写。

[原始生产输出与审批证据](2026-10-05-currency-runtime-v9.json)保持原样。下一步仅将此单例与原自然冒险已完成支线/成长/恢复证据合并汇报，不再调用模型或重跑整章。

收尾验证：当前完整530项unittest通过（3.870秒），新脚本/测试compile与git diff --check通过；模型调用已全部结束。测试数量是回归证据，不替代玩家叙事或数值语义验收。
