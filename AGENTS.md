# AGENTS.md

本文件是后续 Agent 在本仓库工作的操作手册。先读 `README.md` 获取用户视角，再读本文件确认维护规则；涉及结构或排障时继续读 `docs/ARCHITECTURE.md` 和 `docs/RUNBOOK.md`。

## 项目事实

- 这是一个 Python 3.12、`src/` layout 的 FastAPI + Jinja2 本地 Web 应用。
- 启动入口是 `python -m one_person_dnd`，实现位于 `src/one_person_dnd/launcher.py`。
- 默认启动只接受 loopback host；监听非 loopback 地址必须显式传 `--allow-non-loopback`。这只是风险确认，不是认证。
- 本地配置是项目根 `api_config.ini`，运行时数据库是 `.one_person_dnd/one_person_dnd.sqlite3`。二者都在 `.gitignore` 中，不要提交。
- LLM 当前通过 OpenAI-compatible `/chat/completions` transport 工作；`openai_compat` 和 `deepseek` 已有 provider preset，DeepSeek 默认 `https://api.deepseek.com/v1` + `deepseek-chat`。
- 测试框架是标准库 `unittest`，CI 命令见 `.github/workflows/ci.yml`。

## 当前重构状态

- Web 回合默认进入 `agents/reviewed_turn.py`：事实快照 → WorldArbiter LLM → 冻结检定/战斗 → Narrator LLM → AdherenceJudge LLM → 原子发布。三角色可共用私人 DeepSeek profile，但各自是独立请求；不能把确定性检查冒称语义 Agent。历史、普通 POST 与 SSE final 统一经 `web/turn_presenter.py` 组装。
- Schema v15：v12 guard 审计、v13 `turn_runs` 检查点与 `semantic_audit_json`、v14 `combat_encounters`、v15 审批上下文归档。历史/重放/快照只使用冻结审计，不按当前角色状态重评旧提案。实际可玩性和云上线必须另有真实验收，测试通过不等于已部署。
- 每次推进结构、模型 provider、UI 信息架构或运行方式时，同步更新本文件、`README.md`、`docs/ARCHITECTURE.md` 和 `docs/RUNBOOK.md` 中受影响的部分。
- `AGENT.md` 只作为兼容入口指向本文件，不要把它扩写成第二套规则。
- 不要提交本地 Coding Agent / IDE 工具产物，例如 `.cursor*`、`.codex/`、`.claude/`、`.agents/`、`.vscode/`、`.idea/`、`docs/superpowers/`。

## 常用命令

```bash
pip install -r requirements.txt
pip install -e .
python -m one_person_dnd --no-browser
python -m compileall -q src/one_person_dnd
python -m unittest discover -s tests -p "test*.py"
```

如果当前环境尚未 `pip install -e .`，可用 `PYTHONPATH=src` 临时运行编译和测试；正式开发仍应使用 Python 3.12 并完成 editable install。

## 结构边界

- Web app factory 在 `src/one_person_dnd/web/app.py`，路由统一从 `src/one_person_dnd/web/routes/__init__.py` include。
- 跨站写请求防护集中在 `src/one_person_dnd/web/security.py`：unsafe method 遇到不匹配的 `Origin` 或 `Sec-Fetch-Site: cross-site` 必须在进入路由前返回 403；无这些浏览器头的本地旧客户端保持兼容。不要在单个路由重复实现。
- 每个页面/功能路由放在 `src/one_person_dnd/web/routes/*.py`，模板放在 `src/one_person_dnd/web/templates/`。
- Web 界面本地化统一经过 `src/one_person_dnd/web/localization/`：`LocaleMiddleware` 将不可变 `Localizer` 绑定到 `request.state.ui`，Jinja 只调用 context processor 注入的 `t()`，浏览器 JS 只调用 `window.DndI18n.t()`。新增可见文案必须同时加入中文/英文 catalog，placeholder 保持一致；不要用进程级全局当前语言，也不要翻译玩家输入、存档字段或 AI 剧情正文。`POST /locale` 只写本地 Cookie 并整页刷新。
- Web 回合展示合同放在 `src/one_person_dnd/web/turn_presenter.py`。路由和历史读取都应先生成同一份 canonical turn 字典；不要在 `game.py` 的三个分支分别序列化掷骰、行动判定、诊断和待审状态。
- Domain objects live in `src/one_person_dnd/domain/`.
- 属性检定的公开入口只放在 `src/one_person_dnd/adjudication/`：调用方使用 `ActionAdjudicator.adjudicate(AdjudicationRequest)`；WorldArbiter 只提供语义计划，不自行拼属性修正/骰点。攻击由 `combat.CombatEngine` 处理，不伪装为 ability check。完整 5E、施法和死亡豁免仍不支持。
- Turn context assembly lives in `src/one_person_dnd/context/`.
- Turn agents and the shared pipeline live in `src/one_person_dnd/agents/`.
- DM next-action response quality checks live in `src/one_person_dnd/agents/response_evaluator.py`; keep them separate from protocol/JSON checks in `ContinuityCriticAgent`.
- LLM provider presets live in `src/one_person_dnd/llm/providers.py`; DeepSeek reuses OpenAI-compatible transport. `/models` is browse-first: existing profiles render as readable cards before a progressively disclosed creation area. DeepSeek remains the first quick-start option inside that creation area, with custom OpenAI-compatible endpoints behind the advanced/custom form. Editing an existing profile with a blank API Key must preserve the stored key, templates must never render saved keys back into an input value, and password fields should use `autocomplete="new-password"`.
- Character sheet parsing and prompt summaries live in `src/one_person_dnd/domain/characters.py`; do not add ad hoc character JSON parsing in routes or prompt builders. The shared summary includes HP/gold/inventory plus abilities, conditions, and notes for both prompt context and the character panel.
- Character sheet change previews and canonical JSON merge behavior live in `src/one_person_dnd/domain/state_changes.py`; use `preview_state_delta()` for review UI and `merge_state_delta()` when applying approved deltas.
- 数据库迁移只改 `src/one_person_dnd/db/schema.py`，按 `SCHEMA_VERSION` 顺序追加 `_apply_schema_vN`，不要跳号。
- 数据库连接统一经 `db/conn.py`，保持外键、WAL、NORMAL synchronous 和 5 秒 busy timeout；不要在 route 中自行 `sqlite3.connect()`。
- DB 读写应通过 `src/one_person_dnd/db/repos/` 中的 repo 模块，避免把 SQL 散进模板或上层业务。
- 回合构建、上下文召回和 Agent 编排放在 `src/one_person_dnd/context/` 与 `src/one_person_dnd/agents/`；`engine/orchestrator.py` 只保留协议修复、持久化、摘要 rollup 和兼容 `run_turn()` wrapper。不要在路由或 `orchestrator.py` 里重新拼一套 turn prompt builder。
- Prompt 协议集中在 `src/one_person_dnd/engine/prompt_builder.py`，解析集中在 `src/one_person_dnd/engine/parser.py`。
- `web/routes/game.py` 只负责把表单变成 `PlayerAction` 和少量 route-scoped overrides。不要在路由里拼接当前场景、角色状态、置顶世界设定或掷骰结果；这些只能由 `ContextPack`/Agent pipeline 读取和注入一次。
- `ContextPack.recalled_context` 是 UI 和 Agent 调试合同：每个条目应包含 `kind`、`title`、`source`、`status`、`reason`、`preview`。`status=included` 表示已进入 prompt，`status=skipped` 表示因 `[memory].context_chars_for_prompt` 预算被裁剪，只用于解释召回；UI 需要显示“已裁剪”。非流式 partial、流式 final renderer 和 `TurnResult` 都要透传它；不要只更新旧的 `recalled_world`。`/game` 的“本回合参考”空状态也必须说明角色、世界、剧情线、故事记忆、掷骰和行动判定等来源，不要只写 WorldBible。
- `ContextPack` 在返回前按字符预算筛选 block：角色/场景/掷骰/行动判定/金手指/置顶世界设定属于核心上下文，应优先保留；低优先级 `story_memory` 应先被裁剪。改 block priority 或预算策略时，同步 `tests/test_context_pack.py`、`tests/test_prompt_builder.py` 和 `tests/test_ui_templates.py`。
- 冻结检定、`character_sheets`、`sessions` 当前场景/状态与 `sessions.pinned_world_notes` 是软预算豁免来源；不要因低预算丢掉权威属性或置顶世界约束。角色 context 还应说明实际 party/legacy 提案形状和物品数组替换语义，避免合法奖励因模型猜错结构被拦截。
- `describe_character_delta_contract()` 是三角色共用的字段语义合同：`gold` 是整金币 GP，不是任意货币枚数；铜/银零钱不可1:1增加gold，保留为带面额数量的inventory物品或省略gold提案，不发明零钱schema或迁移既有存档。数值结构合法不代表奖励币种语义正确。

## 维护注意

- 下述旧 token-stream/修复规则仅适用于显式 `[harness] enabled=false` 或未传 `HarnessConfig` 的程序兼容路径。默认 Web 的 reviewed SSE 只发送阶段进度和审过的 final，不发送草稿；正常 3 次角色调用，语义/协议/可玩性共享一次修复及复审，跨技术重试累计最多 10 次 transport attempt。不能 Judge 失败后静默降级或清空预算。
- `turn_runs` 的版本化事实、角色输出、调用记录与修复次数必须持久化。世界裁判不能看未来骰点；同一 attempt 重试复用冻结值。发布前检查事实版本，角色/世界已变则停止；最终故事、记忆、待审、战斗与 attempt 完成标记在同一事务提交。并发败者未开始的预留应清理，不能令原草稿永久 stale。
- World/Judge 各有一次独立输出格式恢复，Judge 与复核共享该额度，调用前写入 `turn_runs.state_json` 的 `format_recoveries` 并计入总上限 10；它不是第二轮语义/叙事修订。仅明确字段 shape/JSON 错误或 provider `finish_reason=length` 可恢复；未知来源、伪造引用、越权字段及语义拒绝不自动重判。恢复复用原 facts/ruling/draft/冻结骰，不先发布或重骰。
- `basis` 可以引用本回合所有已验证资料 ID，包括低信任审批 audit；引用不是授予权威，不因附带真实审计 ID 拒绝整个合法行动。机械 check 必须至少有一个 confirmed/applied 当前场景、世界或角色来源，不能仅用 pending/audit/摘要/历史。未知 ID 与伪造证据仍硬拒。pending/applied/rejected 表示玩家保存确认，不可据此创造世界内 NPC 复核手续；世界已明确的真实制度仍保留。
- 战斗入口在 `combat/`：用户确认配置，系统冻结先攻/命中/伤害/资源，待审批准或拒绝后再推进。战斗 Agent 不直接改 HP，叙事者不能生成竞争的同轮角色 delta。快照只保存已确认的 before 状态，恢复时清除未来 battle/run/proposal 上下文；审计行可以保留但不可重新成为权威事实。
- Reviewed 路径由 AdherenceJudge 判断叙事结果、选项语义和玩家自主性，不运行 `ResponseEvaluatorAgent` 的关键词否决，也不向 critic 传入 assessment 做结果词匹配。确定性修复只处理缺必需协议/空叙事、越权提案和竞争战斗 delta；可选 JSON 损坏继续抑制不重写。诊断冻结到 `semantic_audit.diagnostics`，历史/重放不重算语义关键词。
- `[harness].deepseek_judge_thinking` 默认开启：只有明确 `deepseek` provider 且精确官方 HTTPS endpoint 的遵循裁判/复核使用独立 thinking/high client，输出预算至少 16384（保留用户更高值）；旧 chat/reasoner alias 映射 flash，原生 flash/v4-pro 保留，未知模型不改。世界裁判/叙事沿用选中 profile，不能改用户 profile、转发到 router 或影响其他 provider。开关关闭则三角色沿用原 client。审计记录 requested/response model、usage 与白名单 finish_reason，不保存或展示 reasoning_content；未知旧 finish_reason 不得由 token 数量反推为确认截断。
- 成长入口在 `advancement/`：玩家从已确认关闭的剧情线中选择里程碑，固定 HP 增量、等级和生命骰以同一待审变更提交，当前 HP 不自动回满；这是项目里程碑政策，不是完整职业/XP 系统。`level`、`combat`、`advancement` 和 `rest` 不允许由 DM `STATE_DELTA` 改写。领取记录随角色卡快照回退，同一里程碑不可重复领取。
- 本地隔离副本可通过 `DND_DATA_DIR`/`DND_CONFIG_PATH` 选择独立数据和配置路径；不要让预览和原存档共用 live DB。owner auth 默认关闭，启用时验证所有业务入口且只支持单进程；`DND_PUBLIC_ORIGIN` 只能来自服务端配置。`--allow-non-loopback`、隐藏 URL、同源检查或 CORS 都不等于登录。密钥、真实数据不进入 Git 或发布包；本轮只发布本地 Preview，操作边界见 `docs/LOCAL_RUNTIME.md`。
- 绿联 NAS 候选配置在 `deploy/nas/`，与本机默认运行方式分开。构建上下文采用白名单，容器强制 owner auth、Secure Cookie、单进程和独立数据卷；默认只发布 NAS loopback 端口。不得把镜像构建或官方快捷方式文档当成 UGREENlink、移动客户端或 SSE 实机验收，也不得为连通代理关闭登录保护或无条件信任转发头。

- SSE 路由 `POST /game/turn/stream` 在流结束后调用 `ensure_dm_protocol_output(..., max_retries=0)`。不要在流式分支追加第二次非流式修复调用，否则某些 provider 不关闭 stream 时会让前端看起来卡住。完成后的 DM 文本必须交给 `TurnPipeline.persist_dm_output()`，以复用 critic 检查和持久化规则。
- 非流式回合可以做一次协议修复：`ensure_dm_protocol_output(..., max_retries=1)`。协议修复后，`TurnPipeline.run_non_streaming()` 会运行 `ContinuityCriticAgent` 和 `ResponseEvaluatorAgent`；当 warning 属于可修复协议/可玩性问题，或下一步选项重复、过于笼统、替玩家宣布结果时，允许追加一次 playability repair prompt，再把修复后的 DM 文本交给 `persist_dm_output()`。不要对 `malformed_state_delta` 做自动重写；它仍由 `persist_dm_output()` 清空结构化 delta 并保留原始 turn log。
- `ActionJudgeAgent` 只保留旧调用方兼容分类；正常回合必须把冻结的 `AdjudicationRecord` 投影为 `ActionAssessment`。`signals` / `warnings` 仍是 prompt 和 UI 合同；改代码名时同步 `tests/test_actions.py`、`tests/test_adjudication.py`、labels、ContextPack 和两种 renderer。
- `ContinuityCriticAgent` 不只是记录警告：非流式路径会用可修复 warning 触发一次 DM 输出修复；冻结检定冲突/未结算却宣布结果也属于可修复项，repair prompt 必须重复不可变数值。`persist_dm_output()` 遇到 `malformed_state_delta` 或 `malformed_thread_updates` 时要清空对应结构化段，避免不可应用 JSON 进入待审队列。非流式和流式都应经过共享入口；流式仍不得追加修复 LLM 调用。中英文诊断文案统一在 `web/localization/catalogs/diagnostics.py`，`web/labels.py` 只派生兼容映射。
- `ResponseEvaluatorAgent` 负责评估 DM 给出的下一步选项，而不是协议分隔符：重复选项、`继续`/`等待` 这类不可行动选项、以及“成功说服/让 NPC 立刻服从”等替玩家宣布结果的选项会进入 `TurnResult.response_warnings`，并在“系统”标签的回合诊断中显示。改 warning 代码名或修复规则时必须同步 `tests/test_response_evaluator.py`、pipeline、路由序列化。中英文显示文案统一在 `web/localization/catalogs/diagnostics.py` 单一来源，Jinja partial 和流式 final renderer 通过 `web/labels.py` 的兼容映射读取，不必再手动同步三份拷贝。流式路径仍不能为 response warnings 追加第二次 LLM 调用。
- DM 必须输出这些分隔符段：`===NARRATION===`、`===CHOICES===`、`===DM_NOTES===`、`===MEMORY===`。可选段是 `===STATE_DELTA===` 和 `===THREAD_UPDATES===`。
- `STATE_DELTA` 不直接改角色卡。它先写入 `state_change_requests`，角色面板用 `preview_state_delta()` 展示可读预览，再由 `/character/change/apply` 通过 `validate_state_delta_json` 校验并用 `merge_state_delta()` 合并。不要把原始 JSON 作为主要审查 UI。
- `THREAD_UPDATES` 不直接改剧情线。它先写入 `state_change_requests`，角色/冒险审查面板用 `preview_thread_updates_json()` 展示可读预览，再由 `/character/change/apply` 调用 `apply_thread_updates_json()` 更新 `plot_threads`。Prompt schema 必须保持 `{"updates":[...]}`；已有线程用 `id` 更新，新线程用 `title` 创建。
- `character_sheets` 是玩家属性的权威 JSON；`ContextPack` 会通过 `summarize_character_sheet()` 注入可读摘要，角色面板也复用同一摘要。`/character/quick_adjust` and `/character/quick_state` should update the same primary character object: use `party[0]` for party sheets, but preserve top-level legacy sheets instead of silently creating a competing `party[0]`. `/character/quick_state` owns structured `conditions`、`inventory` 和 `notes`，不要把玩家输入的物品只塞进 notes。
- 新冒险角色必须写入 `level`、六项 canonical ability scores（STR/DEX/CON/INT/WIS/CHA）和 `skill_proficiencies`。旧角色缺属性时检定可暂按 10 并显示 warning；含混/非法属性或参与熟练计算的非法等级必须 `needs_input` 且不掷骰。
- 角色面板里会改状态的表单（快捷改值、状态/物品/备注、角色卡保存、待确认变更应用/拒绝）必须有 `hx-indicator` 和 `role="status" aria-live="polite"` 的提交反馈，避免玩家点完不知道是否正在处理。
- 游戏页保持 play-first：空章节优先行动，有历史优先故事，输入始终可达。桌面最大内容宽度约 2160px，冒险面板默认约 400px、可在约 340–520px 拖拽；故事高度与面板宽度按 session 保存在 `localStorage`，支持重置。验收 1280×720、1920×1080、2560×1440；窄屏新增 320×740、390×844、430×932、768×1024 及短视口，采用故事单列与冒险抽屉，处理安全区、visualViewport、焦点约束、Escape 和关闭后的焦点归还。不得恢复旧的手机双栏/20vh 故事高度规则，不增加第三栏或亮色主题。
- 行动输入、快速掷骰和最新建议紧邻；建议点击只填入输入框，历史建议默认收起。故事独立滚动，不能挤走输入。空待审不显示 callout。无 WorldBible 与置顶设定时显示轻量世界观提醒，允许去 `/new`、`/memory/world/new` 或持久跳过。紧凑布局不恢复空的高级展开，但有未发送额外线索时要展开并聚焦；`input--compact` 不被通用 100% 宽度覆盖。冒险面板保留角色/世界/剧情/系统标签：角色摘要与待审优先，世界直接显示 WorldBible 摘要和置顶编辑，剧情直接显示开放线程，金手指/JSON/prompt/诊断归系统或高级区。`/new` 保持一级入口。图标使用本地 Lucide sprite，新增图标需保留可访问名称；场景插画只是开场素材，不能冒充用户存档的真实地图。
- 行动输入的 Cmd/Ctrl+Enter 快捷提交必须复用发送按钮状态：空输入、DM 未连接或回合请求进行中时不能通过快捷键绕过禁用按钮。
- 行动表单的 `attempt_id` 是技术重试合同：同一未修改草稿失败后重试必须沿用；玩家修改行动、标签或本回合线索时必须清空并生成新 id；成功后才清空。`TurnPipeline.prepare_turn()` 必须在 LLM 前 commit 裁决记录，已完成 attempt 直接重放旧 turn，不得再调模型或新增 turn。历史只能读 `adjudication_json`，不能重新掷骰。
- 生产 LLM client 必须公开 `request_timeout_seconds`，让 `TurnPipeline` 的生成租约覆盖 provider 重试和协议修复的最长阻塞时间；不能退回固定短租约，让仍在生成的 attempt 被并发请求接管。
- DM `CHOICES` 在历史回合 partial 和流式 final renderer 中都应渲染为 `data-choice-action` 按钮；最新回合建议要同步提升到输入区附近，历史回合建议默认收起。`dice_events`、`action_assessment`、`critic_warnings` 和 `response_warnings` 也要在服务器渲染 partial 和流式 final renderer 中保持一致；`dice_events` 显示在玩家行动下方，critic/response warnings 显示在“系统”标签的诊断区，不要塞进 DM 叙事。
- `/new` 的模型提案和完整生成都只是预览；只有 `/new/apply` 才创建新的 campaign 与首个 session，并写入对应世界设定和角色卡。不得复用或覆盖当前 campaign/session。提案中的冒险名、首章标题和生成后的可读预览都应允许玩家编辑，原始 JSON 只放高级区。
- `/saves/session/restore` 是整个 session 叙事的完整回退，不只是场景/角色状态：`session_snapshots.narrative_json` 保存全部 `turn_logs`/`story_journal_entries`/`plot_threads`/`session_summaries`；恢复前创建自动安全快照，再在同一事务替换叙事、清空 pending request，并从带有效原 request fingerprint 的已恢复 turn 重建 `adjudication_records`。不能保留快照之后或未完成的 attempt ledger。`narrative_json` 为 NULL 的旧快照仍只恢复状态、不删除叙事，但清空未来战斗、待审与 turn_runs，避免其覆盖恢复后的角色。`/saves/session/fork` 仍只复制场景/角色字段，新分支叙事为空。
- `/setup` 只作为兼容入口重定向到 `/models`，不要恢复第二套模型配置表单，也不要通过旧模板回显已保存 API Key。
- `/threads` 页面不要嵌套 `<form>`；关闭/重开等状态操作应是更新表单之外的独立表单。
- `/threads` 页面仍是手动维护入口；DM 建议的 `THREAD_UPDATES` 只能通过玩家确认后的 pending request 应用。
- `.one_person_dnd/` 是用户本地存档，调试时可以复制备份，但不要随手删除或纳入提交。
- `api_config.ini` 可能含 API key。日志、测试输出、文档示例都不要泄露真实密钥。
- 更新 `src/one_person_dnd/web/static/vendor/` 中的内置前端库时，必须同步 `THIRD_PARTY_NOTICES.md` 和 `LICENSES/` 中对应版本的上游许可证；SRD 5.2.1 的指定归属声明保持原文，不要改写。
- README 面向玩家/开发者入口，`AGENTS.md` 面向 Agent 维护规则，`docs/` 面向结构和运维细节；不要把同一段长说明复制到多处。

## 验证标准

改业务逻辑后至少运行：

```bash
python -m compileall -q src/one_person_dnd
python -m unittest discover -s tests -p "test*.py"
```

未安装包时的临时验证命令：

```bash
PYTHONPATH=src python -m compileall -q src/one_person_dnd
PYTHONPATH=src python -m unittest discover -s tests -p "test*.py"
```

改 Web 路由、模板或启动逻辑时，还要本地启动：

```bash
python -m one_person_dnd --no-browser
```

然后访问 `http://127.0.0.1:8000`，至少检查首页、`/models`、`/saves`、`/game` 能加载。需要真实 LLM 的功能可用 `/models` 的测试按钮验证。

## 文档更新规则

- 新增页面或路由：更新 `README.md` 的能力/使用流程，更新 `docs/ARCHITECTURE.md` 的路由表。
- 新增配置项：更新 `api_config.example.ini`、`README.md` 配置说明和 `docs/RUNBOOK.md`。
- 新增表或迁移：更新 `docs/ARCHITECTURE.md` 数据模型，并在 `AGENTS.md` 保留必要维护规则。
- 新增排障经验：优先放 `docs/RUNBOOK.md`，只有会影响下次 Agent 改代码的红线才放回本文件。
