# 2026-10-04 UI、移动体验与回合 Harness 调研

## 结论与证据边界

产品继续聚焦单人文字冒险：读故事、表达意图、查看冻结裁决、审查状态变化。采用桌面双栏与手机抽屉，减少导航、边框和重复状态；既有模块化 Agent 流程增加确定性提案检查。保留 FastAPI/Jinja/HTMX/SQLite，不因多 Agent 诉求引入额外模型投票或工作流框架。

本次公开网络调研覆盖同类产品官方说明、规则来源、可访问性与浏览器规范、Agent 工程实践。下面产品能力来自公开说明，未购买账号验证其实际连续性效果；工程决策是针对本仓库的推论。浏览器模拟与真实手机硬件验证分别报告。

## 一手参考与采纳决定

| 来源 | 可核实的信息 | 本项目决定 |
| --- | --- | --- |
| [AI Dungeon: Context](https://help.aidungeon.com/how-do-i-manage-context) | 上下文容量由剧情、指令、卡片和记忆共同使用。 | 保留核心状态优先的 ContextPack；把召回解释放在世界面板，不挤占故事。 |
| [AI Dungeon: Story Cards](https://help.aidungeon.com/faq/story-cards) | 世界信息按相关触发词进入上下文。 | 沿用 WorldBible 和 tags，不扩大为每回合全量世界输入。 |
| [AI Dungeon: Memory System](https://help.aidungeon.com/faq/the-memory-system) | 历史摘要和可检索记忆结合支持长故事。 | 保存故事/摘要分层；模型文字不是权威属性更新。 |
| [Friends & Fables](https://fables.gg/) | 提供 AI GM、世界、任务、物品与跨设备体验；其战斗系统是独立能力。 | 保留角色/世界/剧情面板；当前版本不承诺完整 5e 战斗。 |
| [W3C Target Size](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html) | WCAG 2.2 AA 目标尺寸为至少 24 CSS px，带明确间距等例外。 | 手机主操作采用至少 44px 的项目目标；图标有可访问名与焦点。 |
| [W3C Reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html) | 窄视口重排应避免依赖双向页面滚动。 | 验收 320px 起的单列、抽屉和长文本；桌面保持双栏。 |
| [Chrome keyboard viewport](https://developer.chrome.com/blog/viewport-resize-behavior/) | 屏幕键盘可只改变 visual viewport；固定元素需考虑 resize 策略。 | 使用动态高度、安全区和 visualViewport；模拟测试不等同 iOS 真机验收。 |
| [Anthropic: Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) | 可预测流程适合显式 workflow；复杂编排增加成本和延迟。 | TurnPipeline 继续调度已有职责明确的 Agent，增加代码 guard，复用有限修复额度。 |
| [D&D SRD 5.2.1](https://www.dndbeyond.com/srd) | 提供可引用的规则基线。 | 检定数值由代码冻结；不让叙事模型重算，不扩张未实现的规则范围。 |

## 设计规格

墨绿黑 `#101716`、雾白 `#e5eae4`、冷青 `#80c9bd`、锈红 `#dd937d`、金色 `#d1bd83`。宋体/Georgia 承担故事阅读，系统无衬线承担操作，等宽字体承担数值。叙事使用连续阅读区域，卡片只用于重复条目和真正独立的工具。

桌面保留可调整的冒险侧栏；手机主屏保留故事与行动输入，角色/世界/剧情/系统在抽屉中访问。抽屉需支持 Escape、焦点约束、关闭后回到触发按钮；避免每次操作都将页面滚到顶部。建议只填入输入，不自动发送。导航降低常驻入口数量，其他维护页面渐进展开。

验收矩阵：桌面 1280x720、1920x1080、2560x1440；手机 320x740、390x844、430x932；平板 768x1024；短视口模拟键盘。覆盖中文/English、空冒险/已有历史、抽屉、角色待审表单、建议填入、失败重试与流式回合。不得出现页面水平溢出、主要按钮不可达或输入被固定元素覆盖。

## Harness 合同

```text
玩家意图 -> ActionAdjudicator (冻结并提交) -> ContextCurator
  -> DM -> ContinuityCritic + ResponseEvaluator + ProposalGuard
  -> StateKeeper (原文 + guard 审计 + 合法待审提案)
  -> 玩家确认 -> 权威角色/剧情状态
```

非流式复用既有有界修复；流式最终经过相同 guard，但不再追加模型调用。规则保证可验证的属性形状、数值合法性、提案作用域和线程归属；自由文本是否完全符合世界观、奖励是否平衡仍需模型与玩家审查，不能据此宣称已完全防止剧情漂移。

## 生成场景图

工具：内置 `imagegen`，一次生成，随后压缩为 1600x700 WebP（约 284 KiB）。文件：`src/one_person_dnd/web/static/images/expedition-coast.webp`。只在开场/首页使用，不将它表示为任意存档的实际场景。

Prompt: panoramic editorial fantasy book illustration in textured ink and gouache; a clearly readable medieval coastal town at blue hour, a stone footbridge from the left foreground across pale jade water toward a town and lighthouse on the right headland; silver grey sky, muted gold windows, russet roofs; open upper-left sky, no people, no creatures, no text, no logos, no UI, no borders, no blur or deep silhouettes.
