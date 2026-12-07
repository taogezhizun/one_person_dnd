<h1 align="center">one_person_dnd</h1>

<p align="center">
  <strong>中文</strong> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <img src="docs/assets/github/social-preview.jpg" width="1280" alt="one_person_dnd：不用等齐队友，也能开一场 DND；封面展示单人冒险界面和已结算的潜行检定">
</p>

<p align="center">
  <a href="https://github.com/taogezhizun/one_person_dnd/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/taogezhizun/one_person_dnd/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="pyproject.toml"><img alt="Python 3.12+" src="https://img.shields.io/badge/Python-3.12%2B-7aa2f7?logo=python&amp;logoColor=white&amp;labelColor=111820"></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-c07643?labelColor=111820"></a>
</p>

<p align="center">
  带上你的角色，说出你想做什么，冒险就从这里开始。AI 来当 DM，角色和存档都留在本地；界面支持中文与 English，切换不会改写已有内容。
</p>

<p align="center">
  <a href="#快速开始">90 秒启动</a> · <a href="#实机界面">查看实机</a>
</p>

## 为什么值得玩

- **存档归你**：冒险数据保存在项目内的 SQLite；支持多个存档、快照、恢复和分叉。
- **裁决先于叙事**：世界裁判先判断行动，再由规则模块冻结检定或基础战斗结果；叙事者讲述后，独立遵循裁判复核。同一技术重试不会重掷。
- **能打到胜败或撤退**：确认角色配置与自定义对手后，结算先攻、近战/远程命中、伤害、暴击和敌方回合；HP 与有限资源仍由你确认后生效。
- **DM 提议，你确认**：角色卡和剧情线变化先进入待审队列，只有玩家应用后才改写权威状态。
- **手机也能继续**：窄屏保留故事和输入区，角色、世界、剧情与系统集中在冒险抽屉；桌面保留可调双栏。

## 实机界面

<p align="center">
  <img src="docs/assets/experience-2026-10-04/desktop.png" width="1200" alt="one_person_dnd 新版游戏界面：合成演示存档中的故事、行动建议与角色面板">
</p>

## 从配置到第一回合

首次只需完成前两步；之后每次行动都沿用同一条可追溯流程。

```mermaid
flowchart LR
    A["1. 配置模型"] --> B["2. 创建冒险"]
    B --> C["3. 输入行动"]
    C --> D["4. 世界裁判与冻结规则"]
    D --> E["5. 叙事与独立复核"]
    E --> F["6. 保存故事并确认变更"]
```

## 快速开始

要求：Python 3.12。

```bash
git clone https://github.com/taogezhizun/one_person_dnd.git
cd one_person_dnd
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
python -m one_person_dnd
```

默认会打开：

```text
http://127.0.0.1:8000
```

如果不想自动打开浏览器：

```bash
python -m one_person_dnd --no-browser
```

指定地址或端口：

```bash
python -m one_person_dnd --host 127.0.0.1 --port 8000 --no-browser
```

应用默认只允许监听 loopback 地址。确实要从局域网访问时，必须显式确认风险：

```bash
python -m one_person_dnd --host 0.0.0.0 --allow-non-loopback --no-browser
```

非 loopback 模式会把本地存档和模型配置页面暴露给网络；内置同源写请求防护不能替代登录认证，只应在可信网络或另有访问控制时使用。

隔离试玩副本、可选访问保护、备份与干净打包见 [本地运行](docs/LOCAL_RUNTIME.md)。访问保护默认关闭，不改变本机快速开始；本轮交付是本地游戏预览，不包含云服务创建或部署。

绿联 NAS 自托管见 [NAS 部署](deploy/nas/README.md)：2026-10-08 已验证固定 HTTPS 登录、浏览器布局和一批合成数据跨单容器重启保留；用户在 NAS 配置的私人 DeepSeek 连接成功，一次非检定观察回合发布并在刷新后保留。阶段即时 SSE/弱网重连、模型配置再次重启后的持久化、真实手机 NAS app 与长期玩法仍待验收。

## 第一次游玩

需要英文界面时，点击顶部导航中的 `English`；语言偏好会保存在本地 Cookie 中。

1. 打开 `/models`，配置一个模型。
   - 页面会先列出已有配置；没有可用配置时，展开“添加模型”。
   - DeepSeek 是创建区里的快速方案；自定义 OpenAI-compatible 服务放在高级配置中。
2. 打开 `/new`，写下冒险构想，或点击“帮我想一套”让模型先生成可编辑提案。确认冒险名、首章标题、世界设定和角色卡后，系统会创建一份独立冒险，不覆盖当前存档。
3. 打开 `/game` 开始行动。如果当前冒险没有世界设定、当前章节也没有置顶设定，游戏页会先提醒你生成、手写或暂时跳过。新章节会优先显示行动输入区；已有历史的章节会优先显示故事记录。
4. 最新一回合的 DM 建议会组成输入框上方的“行动甲板”；点击只会填入输入框，仍可编辑后再发送。旧回合建议默认收起。
5. 角色状态、剧情线和冻结战斗结果先在冒险面板中预览，再选择应用或拒绝。角色标签的“角色装备与遭遇设置”可仅保存装备和生命骰配置，不必创建战斗；启动遭遇时再确认对手和出口、掷先攻。每轮批准后才能结算下一轮。

## 常用页面

| 页面 | 用途 |
| --- | --- |
| `/models` | 浏览、管理和测试模型配置；创建入口按需展开。 |
| `/new` | 从自由构想或模型提案创建一份独立的新冒险。 |
| `/game` | 主游玩页面；缺少世界观时会提示生成、手写或跳过。 |
| `/saves` | 浏览冒险与章节，管理快照、恢复和分叉；恢复前自动创建安全快照。 |
| `/memory/world` | 浏览和管理世界设定。 |
| `/memory/story` | 查看剧情摘要。 |
| `/threads` | 管理剧情线和任务线。 |

## 游戏页怎么读

- **故事对话**：当前冒险的主要阅读区域；右下角手柄可以拖拽调整故事记录高度。
- **下一步行动**：输入你想做的事。有失败意义的探索/社交行动会按角色卡结算一次属性检定；输入中的 `d20`、`1d20+5`、`2d6-1` 会作为原始手动骰展示，不会再偷偷叠加角色修正。
- **系统检定**：世界裁判只提出检定计划；规则模块计算属性、熟练、骰面和结果，叙事者和遵循裁判不能改骰。网络失败后原样重试不会重掷，已完成的 attempt 不会新增第二个回合。
- **行动甲板**：最新一回合的 DM 建议紧邻输入区横向排列，点击后只填入输入框；旧回合建议收在对应故事记录下。
- **系统判定**：世界裁判根据当前事实区分自动完成、需要检定、不可能、需要补充信息和规则暂不支持，不提前读取未来骰点。
- **系统诊断**：模型协议、选项质量和其他技术提示集中放在右侧“系统”标签，不打断故事阅读。
- **世界**：展示当前场景、置顶世界设定、已保存的 WorldBible 条目摘要，以及本回合进入 prompt 或被裁剪的角色、世界、剧情线、故事记忆、掷骰和行动判定信息。
- **冒险面板**：集中管理角色、世界、剧情线和系统工具。桌面采用故事区加约 400px 面板的双栏结构，最大内容宽度约 2160px；故事和面板各自滚动，尺寸可拖拽并按章节保存。手机通过冒险面板按钮打开抽屉，关闭后回到故事；输入区适配窄屏与安全区。

默认回合流程已接入三个独立上下文的 LLM 角色：**世界裁判 → 叙事者 → 遵循裁判**，通常沿用你选中的模型 profile。遵循裁判复核世界约束、冻结结果、角色自主性与无依据奖励；结构化校验继续拦截非法数值、越权字段和当前章节之外的剧情线修改。未经复核的草稿不会直接发布为故事；最多一次叙事修复及一次复核，不无限循环。正常回合需三次逻辑模型调用，叙事修复时增加两次；世界裁判和遵循裁判各可另做一次格式/截断恢复，遵循裁判与复核共用这个额度。恢复不会重新掷骰或放宽权限，重试仍计入持久的回合预算（默认上限 10 次）与截止时间，provider 网络重试另计；费用和等待时间会高于旧单 DM 流程。进度和诊断放在系统区域。

`api_config.ini [harness]` 默认 `enabled = true`；关闭会回到兼容单 DM 流程，不享有上述语义审查与自然语言基础战斗流程。多角色复核仍可能判断错误，合法提案最终由你确认；已保存的角色卡才是权威状态。

仅当 profile 的 provider 为 `deepseek`，且 endpoint 精确指向官方 `api.deepseek.com` 时，遵循裁判及修复后的复核默认启用 thinking high，输出预算至少 16384 tokens（已有更高值保留）：兼容别名 `deepseek-chat` / `deepseek-reasoner` 转为 `deepseek-flash`，原生 `deepseek-flash` / `deepseek-v4-pro` 保留模型。世界裁判和叙事者保留原配置，不改写已保存的 profile。可用 `[harness] deepseek_judge_thinking = false` 关闭；其他 provider 或路由服务不会被替换。定向 A/B 和自然章观察不代表总体可靠率，旧非 thinking 测试也不能与新版混为一次验收。

### 基础战斗边界

基础子集参考 SRD 5.2.1，骰子使用 `d20`：先攻、单次近战/远程攻击、射程劣势、命中/暴击与伤害、敌方移动和攻击、闪避、脱离、疾走撤退、借机攻击，以及治疗药水、短休息生命骰和长休息。对手数值与出口先由玩家明确确认，未知装备不会自动套上假属性；旧角色先确认可编辑配置。每次玩家行动及随后敌方行动冻结为一份待确认结果，确认前不改角色 HP 或资源，也不能再结算下一轮；拒绝则回退到此前的已确认状态。

这是简化的单线距离遭遇，不是完整 5E：不支持网格/掩护、法术、豁免、职业额外攻击、武器精通和死亡豁免。HP 归零表示单人遭遇失败/倒地，不直接宣布角色死亡。抵达已确认出口才能撤离，脱离不等于自动逃跑。休息须明确确认安全与时长，战斗中不能休息；长休息有间隔限制，弹药和药水不会补回。胜利、撤退或失败后可继续故事；奖品仍需有依据并单独确认。

### 里程碑成长

已确认生命骰与体质配置的角色，可在角色标签中选择一条已确认关闭、尚未领取的剧情线作为升级里程碑。是否值得升级由玩家明确选择，这不是自动满足 SRD 的 XP 门槛。预览和批准后才增加一级、最大 HP 与一枚生命骰；使用 SRD 固定 HP 增量，**当前 HP 不增加，不治疗伤势**，药水与弹药不补回。熟练技能检定随等级计算，手填武器加值仍需自行核对。每条里程碑只能领取一次，领取记录随角色卡快照恢复；活动战斗或待审状态冲突时不能领取。最高 20 级，不自动实现新职业特性、法术、专长或多职业成长。

只玩探索也可先“仅保存角色配置”，再使用休息表单或里程碑成长，无需先制造敌人。休息结果也先待审，批准前不恢复 HP 或生命骰。

目前定位仍是可试玩的 Preview，不是稳定版或完整 5E。官方私人 DeepSeek 已在两批隔离合成存档中各发布 13 个回合：固定调查章覆盖领取、消耗、拒绝、失败换策略、结案与恢复；自然救助支线还覆盖基础战斗和明确里程碑成长。两批均从保留数据库的失败阶段续跑，跨 v7/v8，不是当前版本从零的完整章可靠率测试。

自然章仍保留“一铜币被写成一金币”的真实错账反例；v9 独立定向领取经生产 pipeline 和实际审批只新增一枚铜币、`gold=10` 不变，但这个单例不能证明所有奖励或长篇连续性正确。已发布回合累计模型阶段耗时中位数约 19/29 秒，慢回合约 75/81 秒，不含人工审批和跨进程恢复等待。长期成长、战斗平衡和总体可靠性尚未验证；截图仍是合成演示。详见 [发布验收与证据边界](docs/research/2026-10-06-release-acceptance.md)。

## 本地数据和配置

项目默认把运行数据放在仓库目录内，方便备份和迁移：

- `api_config.ini`：本地配置，可能包含 API Key，不会提交到 Git。
- `.one_person_dnd/one_person_dnd.sqlite3`：本地 SQLite 数据库，不会提交到 Git。
- `api_config.example.ini`：可提交的配置示例。

`/models` 中保存的模型 profile 优先于旧版 `api_config.ini [llm]`。如果数据库里还没有 profile，应用会把已有 `[llm]` 配置导入为“默认配置”。

## 备份

先停止正在运行的应用，再复制 SQLite 文件；WAL 模式下只复制运行中的主数据库文件可能得到不完整备份。

```bash
cp api_config.ini api_config.ini.backup
cp .one_person_dnd/one_person_dnd.sqlite3 .one_person_dnd/one_person_dnd.sqlite3.backup
```

不要把 `api_config.ini`、`.one_person_dnd/` 或真实 API Key 提交到 Git。

## 开发者入口

常用验证命令：

```bash
python -m compileall -q src/one_person_dnd
python -m unittest discover -s tests -p "test*.py"
```

如果当前环境还没有 `pip install -e .`，可以临时使用：

```bash
PYTHONPATH=src python -m compileall -q src/one_person_dnd
PYTHONPATH=src python -m unittest discover -s tests -p "test*.py"
```

项目结构：

```text
src/one_person_dnd/
  launcher.py              # CLI 参数、Uvicorn 启动、自动打开浏览器
  config.py                # api_config.ini 读写
  llm/                     # OpenAI-compatible client 和 provider presets
  domain/                  # PlayerAction、ActionAssessment、CharacterSummary 等领域对象
  adjudication/            # 可重放的属性检定与 attempt 幂等记录
  combat/                  # 冻结基础战斗、有限资源与待确认事务适配
  context/                 # ContextPack、上下文选择和组装
  agents/                  # 世界裁判、叙事、遵循裁判、校验、可恢复回合与 TurnPipeline
  engine/                  # prompt、DM 协议解析、回合编排、掷骰、guardrails
  db/                      # SQLite schema、迁移和 repo 层
  web/                     # FastAPI routes、统一回合 presenter、Jinja2 templates、static assets
tests/                     # unittest 测试
```

更多维护文档：

- [多 LLM Agent 设计](docs/MULTI_AGENT_DESIGN.md)：已接入的角色职责、可恢复回合与历史离线实验；离线角色比较不等于游戏效果验收。
- [本地运行](docs/LOCAL_RUNTIME.md)：隔离路径、默认关闭的访问保护、备份恢复与干净 wheel。
- [AGENTS.md](AGENTS.md)：给后续 Agent 的项目约定、维护边界和验证命令。
- [docs/PRODUCT_DESIGN.md](docs/PRODUCT_DESIGN.md)：产品定位、桌面/移动体验、视觉方向和 Harness 边界。
- [本轮调研](docs/research/2026-10-04-experience-harness.md)：公开来源、设计取舍和验收矩阵。
- [发布验收](docs/research/2026-10-06-release-acceptance.md)：当前预览的回归、真实玩法证据与剩余边界。
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：模块、路由、数据模型、回合流程和 prompt/memory 机制。
- [docs/RUNBOOK.md](docs/RUNBOOK.md)：本地运行、配置、备份、排障和发布前检查。

## 许可证与归属

项目自身代码使用 [MIT License](LICENSE)。SRD 5.2.1 的必要归属声明和仓库内置前端库的许可证原文见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
