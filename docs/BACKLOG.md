# 本批待办（BACKLOG）

> 规则见 `WORKFLOW.md` ①：M/L 级需求必须登记在这里，不允许只存在于对话或记忆里。
> 状态：`todo` / `doing` / `blocked` / `done`。

## 上批：P0 骨架（目标：能存、能召回、能断言）—— 已收口

| ID | 类型 | 级别 | 事项 | 验收标准 | 状态 |
|---|---|---|---|---|---|
| P0-1 | feat(schema) | L | `memories` / `memory_links` / `episodes` / `events` 建表 + 迁移框架 | 空库初始化成功；`schema_version` 可读；重复初始化幂等 | done |
| P0-2 | test(store) | L | 把 INV1/INV3/INV5/INV6/INV12 落成断言测试 | 每条 INV 至少 1 个会红的用例（先写反例证明断言有效） | done |
| P0-3 | feat(store) | L | `write_service` 单一写入口（事务边界、`seq` 分配、`content_hash` 幂等） | 并发两个进程各写 100 条：无重复、`seq` 连续无洞 | done |
| P0-4 | feat(recall) | M | FTS5 + 中文 2-gram 召回，两因子打分（相关性 + 重要度） | 200 条种子数据、20 个查询人工命中 ≥70%；单次召回 <100ms | done |
| P0-5 | feat(cli) | M | `remember` / `recall` 两个命令 | 断网、无 API key 时可用 | done |
| P0-6 | docs(design) | S | 冻结 schema 后回填设计文档 §8.1 的实际 DDL | 文档 DDL 与代码一致（脚本比对） | done |
| CI-1 | chore(ci) | L | 升级 `actions/checkout` / `actions/setup-python` 到 v7 | CI 无 Node20 弃用告警；门禁全绿 | done |
| GOV-1 | chore(governance) | L | main 分支保护（禁直推、必需 gate、禁强推/删除、线性历史）+ 小改动快车道 | 直推 main 被服务端拒绝；文档类改动可一条命令合入 | done |

**实测结果（2026-11-10，本机 Python 3.13.12 / SQLite 3.53.1）**

- 门禁：`ruff` 0 问题 / `mypy --strict` 0 问题 / `pytest` 107 passed / `pip-audit` 0 漏洞（项目依赖为空；本机共享环境里的第三方包漏洞不计，见 m-3）/ `python -m build` 出 wheel。
- 检索基线：200 条种子（40 主题 × 5 措辞）、20 查询，hit@5 **19/20 = 95%**（门槛 70%）；p50 0.4ms、p95 0.63ms（门槛 100ms）。
- 并发：两进程各写 100 条 → 200 个唯一 id，`seq` = 1..200 无洞（连跑 5 次稳定）。
- 唯一未命中的查询是「用什么数据库存储数据」——问句太泛，"数据/存储"命中了一堆邻近主题。合成种子的局限，等 P1.5 真实日志再校准。

## 上批：P1 生命周期（目标：会忘、能复原、能追责）—— 已收口

| ID | 类型 | 级别 | 事项 | 验收标准 | 状态 |
|---|---|---|---|---|---|
| P1-1 | feat(schema) | L | schema v3：`memories` 补 `archived_at` / `deleted_at` / `decayed_at`，`events` 补 `scope` / `visibility` | v2→v3 旧库升级用例；文档 DDL 同步门禁绿 | done |
| P1-2 | feat(store) | L | 生命周期写口：`touch_recall` / `pin` / `archive` / `unarchive` / `forget` / `restore` / `purge_expired` / `resolve_arbitration` | 每个动作有状态 + FTS + 审计事件三件套断言 | done |
| P1-3 | feat(lifecycle) | L | 衰减与遗忘阶梯：heat 半衰期、dormant、auto-archive、回收站、容量上限 | 时间可注入；`pinned` 全程豁免；只用 `now` 参数就能模拟 180 天 | done |
| P1-4 | feat(lifecycle) | L | 睡眠维护周期：单事务、dry-run、报告、幂等、失败整体回滚 | 中途抛错时 heat 也回滚；连跑两次第二次不动 | done |
| P1-5 | feat(recall) | L | 召回记账（Q-8）、weight/confidence 因子、`expand`、`explain` | 命中才记账；`record=False` 只读；explain 覆盖四道闸 | done |
| P1-6 | feat(cli) | M | `explain` / `expand` / `forget` / `restore` / `pin` / `sleep` | 断网、零 API key 可用 | done |
| P1-7 | test(lifecycle) | L | 500 轮连续使用不膨胀 | 活跃条数钉在软上限；总量零丢失；后段注入规模与耗时持平 | done |
| P1-8 | docs(design) | S | 附录 F：P1 落地范围与偏差 | 未落地项逐条给理由 | done |

**实测结果（2026-11-11，本机 Python 3.13.14 / SQLite 3.53.1）**

- 门禁：`ruff` 0 问题 / `mypy --strict` 0 问题 / `pytest` **180 passed**（两轮审查修复后复跑）/ `python -m build` 出 wheel（零运行时依赖，`pip-audit` 按 CI 口径跳过）。
- 检索基线：20 查询 hit@5 **19/20 = 95%**，与 P0 完全一致——加 weight/confidence 两项因子没掉点；p50 0.34ms、p95 0.49ms（`record=False`，纯检索）。
- 500 轮压测（每轮 3 写 + 1 召回，每 50 轮一次 sleep，共 1500 条、时间跨度 1500 天）：总量 1500 一条不丢；活跃 **270**（把软上限压到 300 来测容量机制）；归档 1230（`capacity` 1036 / `decay` 194）；FTS 行数 = 活跃条数（归档条目不占索引）。
- 回收站往返：29 天可复原、31 天拒绝；`purge_expired` 只删超期行，且先清 links / arbitration 再删主体。
- 仲裁终态：left/right 输家退出当前区间但行保留、claim 输家转 `archived(refuted)`、`both` 两条都不动、重复裁决被拒、输家已失效时不撞 INV3 触发器。
- 并发用例的成功率：单跑 6/6、全量 16/16 绿；此前在 build 同时进行时失败过 1 次（约 1/20 量级），是 Q-9 那条 Windows 多进程瞬态问题。审查修复批次补了 `BEGIN` 有界重试，但没有清零，故 Q-9 记为"部分收口"而非"已收口"。

## 当前批次：P1.5a 接入面（目标：宿主能调、日志能攒、私有分区不漏）

> 切分理由：a 段全部可在本机自动化验证；b 段（选宿主、配 MCP、连续用 5 天）需要外部时间。
> 设计口径见 §10.6（读路径可见性）与 §10.5（B 档注入落法）。

| ID | 类型 | 级别 | 事项 | 验收标准 | 状态 |
|---|---|---|---|---|---|
| A-1 | feat(schema) | L | schema v4：`injection_log` / `feedback` 两表 | v3→v4 升级用例绿；§8.1.1 文档 DDL 同步门禁绿；旧库升级后原有行不受影响 | done |
| A-2 | feat(store) | L | 写口 `log_injection` / `record_feedback` | 每次都落一行且同事务落 `events`；`feedback` 对不存在的 id 报错而非静默；断言会红 | done |
| A-3 | feat(recall) | L | 读路径可见性口径（§10.6，收口 R-8） | `expand`/`explain` 对 private 无 session 调用方返回"不可见"且**输出不含原文**；`events` 按 scope/visibility 过滤；CLI `--show-all` 可看全部 | done |
| A-4 | feat(adapter) | M | `project_id` 解析（§10.4）+ B 档指针块生成器（§10.5） | git remote / git toplevel / 非 git 路径三种解析用例；指针块重复 install 幂等、uninstall 无残留 | done |
| A-5 | feat(mcp) | L | 零依赖 MCP stdio server + `remember`/`recall`/`expand`/`feedback` 四工具 | `initialize → tools/list → tools/call` 全流程可跑；`recall` 每次落 `injection_log`；断网与零 LLM 均可用；不新增运行时依赖 | done |
| A-6 | test(mcp) | L | 接入面专项门禁 | subprocess 逐行 JSON-RPC 端到端用例；四工具各 ≥1 契约用例 + 错误路径；全门禁绿 + wheel 可出 | done |

**实测结果（2026-11-11，本机 Python 3.13.12 / SQLite 3.53.1）**

- 门禁：`ruff` 0 问题 / `mypy --strict` 0 问题（29 文件）/ `pytest` **227 passed** / `python -m build` 出 `nebula_memory-0.0.3` wheel（零运行时依赖，`pip-audit` 按 CI 口径跳过；wheel 内含新增的 `nebula/mcp/` 与 `nebula/adapter/`，已解包核对）。
- **协议**：真起子进程喂 stdio 跑通 `initialize → notifications/initialized → tools/list → remember → recall → feedback`；故意发一行坏 JSON 后进程不退出，下一条 `ping` 正常响应。`protocolVersion` 原样回显客户端值。
- **注入日志**：命中与未命中的召回各落一行（`memory_ids` 分别是 `[]` 与 `["mem-1"]`），`host`/`project_id` 落全，`chars` 为实际注入文本长度。
- **可见性**：private 条目对别的 session 的 `expand` 返回"不可见"，输出与异常文本**都不含原文**（断言同时查 `9222` 与整句）；历史版本按同口径过滤并给出"N 个版本不可见"；无分区信息的历史事件不返回。反例验证：去掉 private 判定后 11 条用例里 6 条变红。
- **反馈回连**：用 `json_each` 而非 `LIKE` 找最近注入——专测 `mem-1` / `mem-10` 前缀歧义，反馈不会挂错注入。
- **project 解析**：remote / toplevel / loose / manifest 四种来源各有用例；同一 remote 的两个本地路径得到同一个 id（这正是它存在的理由）。
- **指针块**：install 幂等（第二次 `unchanged`）、uninstall 后原文逐字节恢复、CRLF 文件保持 CRLF、标记不成对时抛错且一个字节不改。手动往返冒烟已跑。
- **loose 目录**：非 git 目录不让路径 hash 冒充项目边界——读过滤不用它、`remember` 默认退回 `global`、显式要 `scope=project` 时要求给真 id。

**未覆盖、留给 b 段**：真宿主上的工具调用成功率（模型会不会主动调 `recall`）、5 天 ≥300 条注入记录、三项指标报告、阈值是否要调。这些都需要真实对话量，本机自动化测不出来。

**b 段范围外清单**（明确不在本批做）：选宿主与写配置、指针块写进真实仓库、连续 5 天使用、`nebula report` 三项指标、阈值校准结论、负反馈是否降 `confidence`（要基线才能定降多少，现在拍数字就是猜）。

## 当前批次：P1.5c A 档自动召回（目标：模型不用决定查不查）

> **已合入 main `234bc33`（PR #12，squash）**。仅剩 C-7 的实机数据在攒。
>
> 起因：P1.5b 接入后两天**自发 `recall` 为 0**（14 次调用全是用户显式要求触发）。
> 指令块确实在注入路径上，模型读得到规则但不执行——B 档"靠指令驱动自觉"的假设被证伪。
> 方案与两轮评审见 `.plans/`、`.reviews/`（过程稿，不入库）；契约已写进 §10.7。

| ID | 类型 | 级别 | 事项 | 验收标准 | 状态 |
|---|---|---|---|---|---|
| C-1 | docs(design) | L | §10.7 A 档注入契约 + §9.4 前缀约束偏差登记 | 预算/去重/记账/fail-open/隐私/偏差逐条可查；不假装满足前缀约束 | done |
| C-2 | feat(hook) | L | `prompt_submit`：按 prompt 自动召回 + 增量去重 + 内部消息过滤 | 同 prompt 两轮只记一次账；内部消息零副作用；任何异常退出 0 | done |
| C-3 | feat(hook) | L | `session_start`：开场块 + 非查询选取路径 | pinned 与项目 top-N 按 `importance/heat`；private/他项目不出现；不记账 | done |
| C-4 | test(hook) | L | 契约 / 记账 / 去重 / fail-open / 预算 / 可见性用例 | 36 条新用例，关键断言做变异测试（改坏必红） | done |
| C-5 | chore | M | `scripts/coverage.py`：transcript 数分母的覆盖率统计 | 能给出分会话明细；"只有注入没有 transcript" 单独标出 | done |
| C-6 | chore(host) | L | 宿主配置：两个 wrapper 脚本 + `settings.json` 换掉探针 | hook 由 Git Bash 绝对路径调起，库/解释器走绝对路径 | done（待重启生效） |
| C-7 | test(e2e) | L | 实机连续使用的验收数据 | 覆盖率 ≥80%、每轮 ≤600 字符、`open→stdout` p95 <200ms、`feedback` ≥1 | **doing（2026-12-03 起可攒；prompt 通道已生效，`SessionStart` 在 `resume` 形态下未进上下文、`startup` 待复验）** |
| D-1 | fix(hook) | M | `SessionStart` 真机拿不到 `cwd` → 开场块恒空；覆盖率分子把空注入算成满分 | 项目身份三级兜底（payload → env → 进程 cwd，后两级过 transcript 校验）；覆盖率分子要求 `chars>0` 且与分母同窗口；两类新用例做变异测试必红 | done |
| D-2 | fix(hook) | M | `SessionStart` 开场块没进上下文，当时归因于纯文本 stdout 的格式 | 改走 `hookSpecificOutput` 契约（`continue` + `hookEventName` + `additionalContext`），与 `UserPromptSubmit` 同一份实现；用例断言落在 JSON 结构上 | done（格式已改；**根因未证实**——纯文本同样是两家文档支持的形态，见下 D-2 的更正） |
| D-3 | fix(hook) | M | 开场块落了日志但没进上下文，却仍参与去重 → prompt 通道整会话静默 | 去重两支都排除 `query LIKE 'session-start:%'`；`SESSION_START_PREFIX` 收进 `common` 两处共用；新用例两支各做变异测试必红 | done |
| D-5 | fix(hook) | M | PR #15 第二轮审查（2026-12-11）：transcript 校验的子串兜底会采纳错项目；env 候选被否决即 `return`，堵死后级；缺 `CODEBUDDY_PROJECT_DIR` | 校验按 `project_id` 比（读 transcript 头部的会话 `cwd`）；否决只针对该候选；补环境变量；存活的变异全部必红 | done |
| D-6 | test(hook) | M | 同上：D-1 / D-2 的修复没有入口级回归用例，把两个入口的修复整体撤掉全量仍全绿 | 两个入口各有「payload 不带 `cwd`」用例；env 级拒绝、`hookEventName` 断言补齐 | done |
| D-7 | chore | S | 同上：覆盖率脚本看不见任何开场行（含 `chars=0` 的） | 开场注入与空开场单列 | done |
| D-8 | fix(hook) | L | 同上：行类型靠 `query` 前缀区分，用户原话以 `session-start:` 开头会被当成开场行（不进去重集、不进分子） | `injection_log` 加 `kind` 列，去重与覆盖率按列判定 | backlog |
| D-9 | test(e2e) | M | 同上：`SessionStart` 各形态是否进上下文未定——只有 `resume` 的模型自报，`startup` 未复验 | {纯文本, JSON} × {startup, resume} 四格模型自报对照；据此决定是否停用该通道、是否把去重排除收窄到 `resume` | todo |

**已实测（2026-11-15，本机）**

- 门禁：`ruff` 0 / `mypy --strict` 0（37 文件）/ `pytest` **301 passed**。
- 单体耗时（真库副本，19 条记忆）：`prompt_submit` 注入 1 条 36ms（冷）、二轮 6ms；
  `session_start` 开场 3 条 6–7ms。均远低于 200ms 门槛。
- 去重：同一 prompt 第二轮不注入、`recall_count` 不涨、`injection_log` 落一行 `[]`。
- 记账边界：变异成 `record=True` → 用例红；开场块改成记账 → 两轮会话即把 `recall_count`
  推到 2（正是要防的污染）。
- 覆盖率脚本在**上线前**的基线：58 轮 / 0 行 = 0.0%。这不是"没测出来"，是"确实一次没注入"。
- 端到端（按宿主调用方式，Git Bash 绝对路径调 wrapper）：两条通道都退出 0，stderr 有摘要，
  开场块按 `〔本项目〕` 正常渲染。

**上线前待办**

- ~~重启 WorkBuddy~~：已完成，2026-11-17 审查会话确认**开场块确实进了上下文**
  （`[记忆|会话开始] 项目 agent-memeory-brain` + 4 条）——`SessionStart` 的纯文本 stdout 通道成立。
  （**2026-12-03 撤回**：那次是手工跑 wrapper，不是宿主真调用，见 D-1。）
- 覆盖率还差数据：近 2 天只有 3 轮（2 行注入，66.7%），样本太小，C-7 继续等真实使用。

**本批明确不做**：`Stop` 自动写入（§10.7 非目标 1）、`PostCompact` 清去重集（已知限制 2）、
private 分区注入（已知限制 1）、会话累计预算的 12k 降级阶梯（等真实用量）。

## 本轮：P1.5d 复查修复（2026-12-14）

> 来源：对 main 的独立复查。F-1..F-6 本轮修；F-7/F-8 需要策略或独立迭代，登记备查。

| ID | 类型 | 级别 | 事项 | 验收标准 | 状态 |
|---|---|---|---|---|---|
| F-1 | fix(recall) | M | FTS 候选先 LIMIT 后过滤：同一 `fact_key` 更新 >100 次或别的项目/私有分区 >100 条时，当前可见条目被挤出候选，召回返回 0 条 | FTS 查询在 LIMIT 前应用状态/有效区间/分区谓词；被取代条与 `supersede_new` 条退出 FTS；回归覆盖 120 条历史与跨项目 | done |
| F-2 | fix(mcp) | M | `recall` 截断后仍按全量 hits 记 `recall_count`/`injection_log`，`chars` 可超过 4000 | `record=False`、按实际返回的 hits 记账、记账与日志同一事务；回归用例 | done |
| F-3 | fix(mcp) | M | `remember` 接受模型自报 `role=user` 与任意 `project_id`，绕过 INV6 与项目边界 | 默认拒绝 user；`--allow-user-role` 由宿主显式授权；`project_id` 必须等于启动上下文 | done |
| F-4 | docs(mcp) | S | `feedback` 描述承诺"降低注入"但当前只落库 | 描述与行为一致；保留策略另记 F-7 | done |
| F-5 | test(ci) | M | Windows 默认环境的临时路径与编码问题让测试不可移植，CI 只跑 Ubuntu | 测试夹具使用短临时目录、subprocess 显式 UTF-8；CI 增加 Windows 3.11/3.13 门禁 | done |
| F-6 | docs | S | README 状态仍停在 P1.5a 且称"还没有接真实宿主" | README 与设计文档同步当前状态、角色边界与未落地范围 | done |
| F-7 | chore(logs) | M | `injection_log` / `events` 无保留策略，长期增长 | 定下保留/归档规则（events 仍 append-only），再实现清理入口 | backlog |
| F-8 | roadmap | L | L1 内核块、L3 episode 管道、daemon、星图等产品边界 | 按路线图分期落地；本轮只登记，不在 F 批实现 | backlog |

**实测（2026-12-14，本机 Python 3.14.2 / Windows 11）**

- 门禁：`ruff` 0 / `mypy --strict` 0（39 文件）/ `pytest` **385 passed**（默认 Windows 环境，未设置 `PYTHONUTF8`）。
- F-1 复现（修复前）：同一 `fact_key` 更新 150 次后当前条 `mem-150` 存在，查询返回 0 hits；跨项目 150 条同词记录也会挤掉本项目命中。修复后两用例均恢复 1 hit，且 `memories_fts` 只保留当前条。
- F-2 复现（修复前）：5 条 1200+ 字记忆召回输出被截断，`injection_log` 仍记 5 条且 5 条 `recall_count` 全 +1；修复后日志只记实际出现的 id，未出现的条目计数保持 0。
- F-3：默认配置下 `role=user` 与异项目 `project_id` 均在写库前报错；`--allow-user-role` 显式授权后 user decision 可写入。

## D-1：开场通道其实一次都没通（2026-12-03 复核发现，已修）

**怎么发现的**：查项目进度时直接读库，而不是看文档里的"覆盖率 100%"。

```
session    user turn  injection  empty  coverage
6b7c2603           2          0      2        0%
9e0da25c           2          0      2        0%
合计：0 行 / 4 轮 = 0.0%     另有 4 行空注入（chars=0）
（全集口径：0 行 / 212 轮 = 0.0%，另有 8 行空注入）
```

**根因有两层，互相掩盖**：

1. **真机 `SessionStart` 的 payload 没有可用 `cwd`。** 6 行真实调用（3 个会话：5 次 `resume` +
   1 次 `startup`）的 `injection_log.project_id` 全是 `NULL`，而同 session 的 `UserPromptSubmit`
   有 `3ca3f6e1fdd8`。手工喂一个带 `cwd` 的
   payload 立刻出 490 字符 4 条——机制没问题，是输入缺了。开场块只看得见 `global` 分区，
   而库里 20 条没有一条 global，于是**开场通道从未注入过内容**。
   P1.5c 记的「11-17 开场块确实进了上下文 4 条」是**手工按宿主方式跑 wrapper** 得到的，
   不是宿主真调用——这条证据撤回。
2. **覆盖率分子数的是"行"不是"内容"。** hook 每轮都落一行（`chars=0`），旧口径照样记满分；
   分子还按会话全量统计、分母按 `--days` 筛，于是读数能出现 **166.7%**。

**修法**（`nebula/hook/common.py:resolve_payload_project`，两个入口共用）：

- 项目身份三级兜底：`payload.cwd` → `CODEBUDDY_PROJECT_DIR`/`WORKBUDDY_PROJECT_DIR`/
  `CLAUDE_PROJECT_DIR`/`PWD` → 进程 cwd。
  后两级**必须过 transcript 校验**，不一致就不采纳——
  审查 N-3 的"cwd 可能指向别的仓库"仍然成立，失败方向继续是少注入。
  （校验方式在 2026-12-11 改为按 `project_id` 比，见审查记录 M-1。）
- 拿不到项目时 stderr 写清试过什么，不再只剩"无内容 0ms"。
- `coverage.py`：分子要求 `chars > 0`，且与分母用同一个 `--days` 窗口；空注入单列一栏。

**验证**：

- 真机形态复现（payload 无 `cwd`）：`开场 4 条 14ms·cwd来源=env:CLAUDE_PROJECT_DIR`
  （命中的是 env 这一级——进程 cwd 那一级在真机上从未被走到）。
- 反例（`PWD=F:/VibeCodingProject/envhub`、transcript 是本项目）：`无内容 10ms·PWD=…
  与 transcript 目录不符，不采纳`——没有把别人项目的记忆注进来。
  （拒绝来自 `PWD` 这一级；审查 N-5 修掉"校验失败即 `return`"之后，同样的输入会继续尝试
  进程 cwd 并采纳本项目，那才是期望结果。）
- 门禁：`ruff` 0 / `mypy --strict` 0（39 文件）/ `pytest` **359 passed**（新增 10 条）。
- 变异测试：`_transcript_confirms` 恒真 → 拒绝用例红；去掉 `chars > 0` → 空注入用例红；
  去掉分子时间窗 → 窗口用例红。

**已确认（2026-12-11 复核探针 stderr）**：WorkBuddy 5.11.3 给 `SessionStart` 的 payload 不带
`cwd`，但 hook 进程的环境里有 `CLAUDE_PROJECT_DIR`——真机 5 次全是 `cwd来源=env:CLAUDE_PROJECT_DIR`。
所以三级兜底实际靠第 2 级工作；不需要再把 wrapper 的 `pwd` 显式传成 `--project` 候选。

### 重启后复验（同日 16:48）：D-1 生效，但暴露出 D-2

```
session-start:resume   project_id=3ca3f6e1fdd8   chars=661   ids=[mem-21,mem-3,mem-2,mem-22,mem-20]
```

开场块这次真的产出了（重启前同一入口是 `NULL / 0`），项目身份也解析对了。但接着查
`~/.workbuddy/projects/*/*.jsonl` 的 59 个 transcript：**一句 `[记忆|会话开始]` 都没有**。
也就是说 hook 写了 stdout、记了 661 字符，**宿主没把它放进上下文**。

> **2026-12-03 17:20 更正**：上面这条判据**不成立**。宿主根本不把 hook 注入写进
> transcript——prompt 通道成功注入的那一轮，`[记忆|本次检索]` 在 transcript 里同样零命中。
> 这条通道真正有效的依据只有一条：**模型自己上下文里有没有那块文本**。原结论仍然成立
> （当时上下文里确实没有），但"查 transcript"不能当通用判据，后面几轮我用错了好几次。

## D-2：`SessionStart` 改走 `hookSpecificOutput`（同日；根因未证实）

> **2026-12-11 更正（第二轮审查 M-2）**：本节原先的结论——"输出格式一直是错的""纯文本
> stdout 被宿主忽略""`emit_plain` 的那条依据是错的"——**都不成立**。两家宿主文档都写明
> `SessionStart` 的纯文本 stdout 会进上下文：Claude Code Hooks 参考（退出码一节：
> *"Claude Code adds plain-text stdout as context"*；`SessionStart` 一节：*"a hook that only
> adds context can print it without building JSON"*），以及 WorkBuddy 官方 Hook 参考指南
> （「退出代码 0……但 UserPromptSubmit 和 SessionStart 除外，其中 stdout 会添加到上下文中」
> 「仅将未解析为 JSON 对象的 stdout 作为纯文本兜底上下文」）。`continue` 是可选字段
> （默认 `true`），两家的 `SessionStart` 示例都不带它——原先引用的"带 `continue` 的官方
> 示例"并不存在。
>
> 当时唯一支撑"纯文本没进上下文"的证据是 16:48 那次 transcript 检查，而 D-4 已判定它不是
> 判据。所以这次改动本身无害（JSON 是两家文档的主通道），但它**没有修好任何已证实的缺陷**：
> 改完之后 `resume` 形态的开场块仍然没有进上下文（D-4）。真正没解决的问题见审查记录 D-9。

当时的判断是 `emit_plain` 的依据错了，于是做了下面的改动；改动保留：

```python
{"continue": True, "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "..."}}
```

**改动**：`session_start` 的 `deliver` 从 `emit_plain` 换成 `emit(EVENT, text)`，删掉
`emit_plain` 这个函数本身。`emit` 补 `continue: True`（可选字段，跟示例对齐）。用例断言从
"stdout 里有字"改成解析 `hookSpecificOutput`——`continue` / `hookEventName` /
`additionalContext` 逐个核对（`hookEventName` 的断言是第二轮审查 M-4 补的）。

**验证**：手工按宿主方式调用，输出 `continue=True / event=SessionStart / chars=661`，
正文以 `[记忆|会话开始] 项目 agent-memeory-brain` 开头。门禁 `ruff` 0 / `mypy` 0 /
`pytest` **359 passed**。

**它没有解决的问题**：开场块进不进上下文。11-17 那次"确认开场块进了上下文"是手工跑
wrapper 得到的，不是宿主真调用的结果（见 D-1）；`prompt_submit` 走的 JSON 在 17:19 被证明
能进（D-4）；开场块在 `resume` 形态下没进，`startup` 形态没有对照过。

## D-3：开场块占着去重名额，prompt 通道整会话静默（同日发现，已修）

### 决定性证据：抓到了宿主真实 payload

wrapper 加了临时 dump（`~/.nebula/_probe/`），拿到 17:00:52 那次真实调用：

```json
{"session_id":"9e0da25c-…","transcript_path":"…","hook_event_name":"SessionStart",
 "source":"resume","permission_mode":"default","client":"WorkBuddy",
 "version":"5.11.3","generation_id":"…","model":"deepseek-v4.1-flash"}
```

两条结论：

1. **payload 里没有 `cwd`** —— D-1 的三级兜底是必需的，不是保险。
2. **宿主确实调了 hook、拿到 1138 字节合法 JSON，而模型自报上下文里没有它**（`resume` 形态）。
   D-2 改格式没解决问题；`startup` 形态当时没有观察。

### 更坏的一层：它把 prompt 通道也堵死了

用户发「hook 注入现在通了吗」时：

- 手工 `recall` 同一句话 → **命中 mem-3 / mem-2 / mem-20**
- hook 实际 → `chars=0`，`跳过·已注入`

因为 `seen_ids` 的第一支是 `WHERE session = ?`（无窗口），开场块那 5 条刚刚以同一个
session 落了日志；第二支的 host 两分钟窗口也命中（开场与 prompt 同一秒）。于是"已注入"
成立，`fresh` 为空，整轮不注入。**而模型其实一条都没看到。**

链条是：开场块输出未被消费 → 日志照记 → 去重认为已注入 → prompt 通道在整个会话里
再也说不出这几条。每一步都返回成功。

### 修法

- `dedup.seen_ids` 的**两支都加 `query NOT LIKE 'session-start:%'`**（只改第一支不够：
  真实场景两支同时命中）
- `SESSION_START_PREFIX` 收进 `nebula/hook/common.py`，`dedup` 与 `coverage.py` 共用
  （避免 N-6 那类常量分叉）
- 新用例 `test_session_start_rows_do_not_suppress_the_first_prompt`；两支各做一次变异，
  都必红
- 文档 §10.7「增量去重」补这条例外，并写明**前提与回滚条件**

**验证**：手工按宿主方式调用，输出 `注入 1 条 14ms`（修复前是 `跳过·已注入`；磁盘记录
`perr-20261203-171125-531.txt`，库里对应 17:11:26 那一行）。
门禁 `ruff` 0 / `mypy` 0 / `pytest` **360 passed**。

### 剩下的判断题（要等下一轮）

prompt 通道现在能产出块了，但**宿主是否消费它**仍然未知——它今天之前没有一次真正输出过
（全被去重挡住）。下一句话之后看本轮上下文有没有 `[记忆|本次检索]`：

- 有 → 宿主认这套契约，A 档成立；`SessionStart`（`resume` 形态）未进上下文，是否弃用等
  审查记录 D-9 的对照
- 没有 → 整个 hook 注入在这台机器上不可用，A 档假设要重估，别再改格式浪费时间

## D-4：prompt 通道确认生效，`SessionStart` 在 `resume` 形态下未进上下文（2026-12-03 17:19）

### 最干净的对照（同一轮、同一秒、同一个 session）

| 17:19:37 同一轮 | `injection_log` | 模型上下文 |
|---|---|---|
| `session-start:resume` | 661 字符 / `[mem-23, mem-21, mem-3, mem-2, mem-22]` | **没有** |
| `你再测试一下` | 204 字符 / `[mem-23]` | **有**：`<system-reminder data-role="hook">[记忆|本次检索] …（mem-23）` |

两个 wrapper 此时结构相同（stderr 落盘、只给宿主干净 stdout），差别只有事件名与内容。
结论（2026-12-11 按 `source` 收窄）：**`UserPromptSubmit` 的 `hookSpecificOutput` 被消费；
`SessionStart` 的在 `resume` 形态下未被消费**（本机 WorkBuddy 5.11.3）。A 档成立，且只靠
prompt 通道就能成立。

> **2026-12-11 更正（第二轮审查 M-3）**：这次对照的 `source` 是 `resume`（探针
> `in-20261203-171936` 与库里的行都是 `session-start:resume`），PR 里引用的另外两次对照
> （17:00:52、17:10:37）也是。`startup` 形态没有对照过：唯一一次（17:44:57，会话
> `93359e27`）发生在本节写完之后，首轮审查自报那一块进了上下文，第二轮审查没能复现。
> 在补上审查记录 D-9 的对照之前，不能据此停用 `SessionStart`。

### 这次成功前动过四个变量，逐个交代

| 变量 | 是否已证明必要 |
|---|---|
| D-3 去重排除开场行 | **是**。修之前同一句话返回 `跳过·已注入` |
| 补一条能命中的记忆（mem-23） | **是**。上一轮 `你再测试一下` 六个字与库里零重叠，召回本来就零命中 |
| D-1 项目身份兜底 | **是**。payload 无 `cwd`（dump 实拍），不兜底就只有 global 分区 |
| stderr 不再交给宿主 | **未证明**。没有做还原对照，属于保守选择——但它同时把 stderr 留成了可查的诊断 |

### 方法上的更正（重要）

**transcript 不是注入是否生效的判据。** WorkBuddy 5.11.3 把注入作为 `system-reminder`
塞进上下文，不落 `*.jsonl`（实测 60 个 transcript 无一例外）；prompt 通道成功那轮同样零
命中。此前几轮反复"查 transcript 证明没注入"，方法本身就是错的——唯一可靠判据是模型
上下文里有没有那段文本，而它只有模型自己能看。注意这是宿主行为：Claude Code 会把注入
文本存进 transcript，这条不能跨宿主套用。

这条要写进 C-7 的验收方式：**验收由模型自报，脚本只统计 `chars > 0` 的行数**，两者
对不上时以模型自报为准。

### 现状与下一步

- C-7 可以开始攒数据了：此前 `chars > 0` 的真实注入是 **0 次**，现在是 1 次（后续继续）
- `feedback` 仍为 0——注入块自带 id 是它唯一的自然触发点，用起来才有数据
- `SessionStart` 建议先**保留但不指望**（它仍在落日志、仍占 661 字符/轮的成本，
  但已不参与去重）。是否停用取决于审查记录 D-9 的对照结果，不按"一周后"计时——
  2026-12-03 17:57 之后没有任何新的 hook 调用，这一周零观察
- wrapper 的临时诊断（`~/.nebula/_probe/` dump、stderr 落盘）**暂不还原**：它是当前
  能工作的状态，改动会重新引入变量。原始版本在 `*.bak-20261203`

## 审查记录（PR #15，独立会话执行，2026-12-03 首轮 / 2026-12-11 第二轮）

原始报告 `.reviews/CODE-REVIEW-PR15-2026-12-03.md`、`.reviews/CODE-REVIEW-PR15-2026-12-11.md`
（过程稿，不入库）。首轮结论「打回修改」，7 条发现到第二轮时一条都没修；第二轮结论
「修复后通过」。第二轮纠正了首轮的两处事实：「17:44 那次靠第 3 级（进程 cwd）才拿到项目」
——探针 stderr 是 `cwd来源=env:CLAUDE_PROJECT_DIR`；「常量改一边没有断言会红」——只改
生产者 2 条红、只改消费者 3 条红。逐条证据如下。**下表的验证是修复会话的自测，不是独立
复审**；独立复核只看 M-1 到 M-4。

| 编号 | 级别 | 问题 | 处理 | 验证证据 |
|---|---|---|---|---|
| **M-1** | Major | `_transcript_confirms` 在严格相等不成立时按"项目名是否为目录名子串"采纳：`service` 被采纳成 `service-admin` 会话的项目、`api` 命中 `capital-tracker`，方向是注错 | 改为读 transcript 头部宿主记录的会话 `cwd`，与候选解析出同一 `project_id` 才通过；读不到时只认目录名严格相等 | `test_sibling_project_name_is_not_adopted`、`test_short_name_inside_another_folder_is_not_adopted`、`test_unreadable_transcript_does_not_resort_to_substring`；变异：加回子串 1 红、不读 `cwd` 2 红。真实数据：60 个 transcript 中 59 个头部可读到 `cwd`，读取中位 0.15ms |
| **M-2** | Major | D-2 的根因结论（「纯文本 stdout 被宿主忽略」「那条依据是错的」）与两家官方文档相反；唯一证据是已被 D-4 作废的 transcript 检查 | JSON 输出保留；`summary.emit` 注释与 D-2 一节按事实改写 | 两家文档原文见 D-2 的更正；该结论只剩更正块与本表里作为被否定的话出现，代码注释与设计文档中为 0 处 |
| **M-3** | Major | 「`SessionStart` 确认失效」写进设计文档，证据只覆盖 `resume`；据此写了「一周后停用」 | 设计文档 §10.7 与 D-4 一节按 `source` 收窄；「停用」改为取决于 D-9 的对照 | 三次探针 `in-20261203-170052` / `-171037` / `-171936` 的 `source` 均为 `resume` |
| **M-4** | Major | 把两个入口的项目解析退回"只认 `payload.cwd`"（即撤掉 D-1）后全量 360 条全绿；删 env 级校验全绿；`SessionStart` 用错 `hookEventName` 全绿 | 补 17 条入口级与单元用例；`_context()` 断言三个字段 | 变异复验：接线退回 → `prompt_submit` 1 红、`session_start` 3 红；删 env 级校验 8 红；用错事件名 6 红 |
| N-1 | Minor | 覆盖率脚本看不见任何开场行，`chars=0` 的连"空注入"栏都不进 | 加 `_openings`；表格加 `opening` 列，合计后单列开场注入与空开场 | `test_session_start_rows_are_reported_separately`、`test_empty_session_start_rows_are_visible`；真实库副本 `--days 8`：7 行开场注入、2 行空开场 |
| N-2 | Minor | 行类型靠 `query` 前缀区分，用户原话以 `session-start:` 开头时这一轮被当成开场行 | 记 D-8（要加列，L 级，本批不改） | — |
| N-3 | Minor | `CWD_ENV_KEYS` 漏了 WorkBuddy 文档明示的 `CODEBUDDY_PROJECT_DIR` | 加入元组首位 | `test_codebuddy_project_dir_is_consulted`；变异：去掉 1 红 |
| N-4 | Minor | D-3 无差别排除开场行；宿主若消费了开场块则首轮重复一次 | 维持现状（方向安全），等 D-9 对照后收窄到确认无效的形态 | 库里 17:44:57 同会话的两行都含 `mem-21` |
| N-5 | Minor | env 级校验失败即 `return`，一个 stale 环境变量让三级兜底退化成零级 | 只否决该候选并继续；`note` 列出被否决的候选 | `test_env_candidate_rejected_by_transcript_falls_through_to_process_cwd`、`test_every_rejected_candidate_is_named_in_the_note`；变异：改回 `return` 3 红 |
| N-6 | Minor | 注释里以「59 个 transcript 零命中」作为 D-3 的证据（D-4 已判定该判据无效）；D-3 之后两处「会被去重集记成已注入」的理由失效 | 7 处证据改为模型自报；两处旧理由改写 | 全仓只剩「重启后复验」一段还提到 59 个 transcript，后面紧跟着 17:20 的更正 |
| n-1 | Nit | 生产者自己拼 `session-start`，与 `common` 的常量分叉 | `session_start` 改用 `SESSION_START_PREFIX` | 变异：改常量 5 红 |
| n-2 | Nit | `common.py`「从来注入过内容」语义相反 | 改为「从未注入过内容」 | — |
| n-3 | Nit | 「注入 3 条 11ms」「3 次真实调用」与磁盘证据不符 | 改为实测值 | `perr-20261203-171125-531.txt`、`injection_log` |

## 审查记录（P1.5c，独立会话执行，2026-11-17）

原始报告 `.reviews/CODE-REVIEW-P1.5c-hook-2026-11-17.md`（过程稿，不入库）。结论
「**打回修复**」，C-1 阻塞合并、M-1/M-2 阻塞 C-7 验收。15 条全部处理，逐条证据如下。

| 编号 | 级别 | 问题 | 处理 | 验证证据 |
|---|---|---|---|---|
| **C-1** | Critical | 另一连接持写锁时 hook 阻塞 **55.3s**（`busy_timeout=10s` × `_BEGIN_ATTEMPTS=5` + 两个写事务），三条承诺全破 | 新增 `nebula/hook/db.py`：hook 自己 connect+migrate，`busy_timeout` 压到 **300ms**，并在迁移**之前**装 progress handler 到点中断；记账与日志合并成一个事务 | 持写锁实测 **2.6s** 返回（旧 55s），stdout 仍有注入块；`test_write_lock_does_not_stall_the_hook_nor_drop_the_injection`；变异：busy_timeout 改回 10000 → 红 |
| M-1 | Major | 覆盖率分母含宿主内部通知（实测 318 轮里 97 轮是 `<task-notification>`），80% 门槛会假红 | 脚本直接 import `nebula.hook.payload` 的两个函数，不写第二份正则 | 新增 6 条 `tests/test_coverage.py`；含 2 轮真实 + 1 轮内部通知的 transcript 数出 2 |
| M-2 | Major | stdout 管道关闭时退出码 **120**（CPython 退出时二次 flush 失败） | `_write` 失败时把 `sys.stdout` 换成 `StringIO`，并**不记账**；顺带兜住 `utf8_streams()` 在 fd 已关闭时抛的 `EBADF` | 子进程 `os.close(1)` 实测 exit **0**（修复前 120），stderr 有「输出失败·未记账」；变异：去掉置换 → 红 |
| M-3 | Major | 去重每轮全表扫 `injection_log`（100k 6.4ms / 300k 20.8ms） | schema **v5** 加 `ix_injection_log_session (session, ts)`；去重拆成两条各自可走索引的查询 | `EXPLAIN` 两条都是 `SEARCH … USING INDEX`；100k 行 `seen_ids` p50 **0.196ms**；`test_migrate_v4_to_v5…` 断言无 `SCAN` |
| M-4 | Major | 记账/落日志失败会连带丢掉本轮注入（块已渲染、stdout 为空） | `_settle` 包 try/except 只写 stderr；输出改为**先 emit 后记账** | `test_accounting_failure_keeps_the_block`（打桩 `log_injection` 抛错，stdout 仍有块）；变异：去掉 try/except → 红 |
| N-1 | Minor | `log_injection` 未传 `now`，一轮两个时钟；去重窗口无上界 | 两处补 `now=parse_ts(stamp)`；窗口加 `ts <= now` | `test_log_row_uses_the_injected_now` 断言日志 ts == T0 |
| N-2 | Minor | 未知 `<tag>` 一律跳过；宿主若改成传包装后的原文，召回整轮失效 | 分两张表：`WRAPPER_TAGS` 剥壳继续召回（只剥整条包住的外壳，保留内容），`INTERNAL_TAGS` 才跳过 | `test_wrapped_prompt_is_unwrapped_before_recall`：带 `<system-reminder>` 的消息仍注入，落库 query 是用户原话 |
| N-3 | Minor | `resolve_for_host(None)` 回落进程 cwd，可能记到别的仓库 | 显式返回 `None`（= 没有项目身份） | `test_host_scope_drops_loose_projects` + 现有 project 用例 |
| N-4 | Minor | 预算"逐条 break"不是最优装箱 | 不改行为，docstring 写明这是有意的（保留分数最高的前 k 条） | — |
| N-5 | Minor | 尾注把 top_k 挤掉也算成"按长度截断" | 改为「（另有 N 条未列出）」 | 相关断言同步 |
| N-6 | Minor | 文档 `AUTO_TOP_K` / 代码 `PROMPT_TOP_K` 分叉 | 统一到代码命名（文档 §10.7 表格改 `PROMPT_*` / `SESSION_MAX_CHARS` / `LINE_MAX_CHARS`） | 文档与 `render.py` 常量逐项对齐 |
| N-7 | Minor | 覆盖率脚本无用例；`stat` 未兜错；`--days` 只看 mtime | 新增 `tests/test_coverage.py`（6 条）；`OSError` 跳过；`--days` 改按轮次 `timestamp` 筛 | 6 条用例全绿 |
| N-8 | Minor | `core_memories` 没进 16 格可见性矩阵 | 矩阵参数化到两个入口（pinned 条目覆盖全部六个分区） | 新增 30 格参数化用例 |
| N-9 | Nit | `Outcome` / `HOST_DEFAULT` 各写一遍；`Payload.event` 未用 | 抽 `nebula/hook/common.py`；事件名不匹配只提示不跳过（跳过会让通道静默失效） | 两入口共用；摘要有「事件名不匹配」 |
| N-10 | Nit | 记账与注入日志两个事务，中间崩溃留不一致 | 合并成一个事务（与 C-1③ 同一处） | C-1 的用例覆盖；`_settle` 单事务 |

**修复后复验（2026-11-17）**：`ruff` 0 / `mypy --strict` 0（39 文件）/ `pytest` **346 passed**。
真库（已迁移到 schema v5）按宿主方式跑 wrapper：注入 1 条 50ms、exit 0。
`feedback` 仍为 0——提醒：注入块自带 id 是它唯一的自然触发点，用起来才有数据。

### 复审（R2，同日，同一审查者）

报告 `.reviews/CODE-REVIEW-P1.5c-hook-R2-2026-11-17.md`（过程稿，不入库）。结论
「**修复后通过**」，首轮 15 条逐条复核通过；新增 2 条 Minor（R2-1 影响 C-7 读数，先修再用）。

| 编号 | 级别 | 问题 | 处理 | 验证证据 |
|---|---|---|---|---|
| R2-1 | Minor | `<user_query>` 用子串 `search`：正文里**提到**这个标签（贴 transcript、讨论 payload）会把话截成标签里的内容，截断后的文本既去召回又落 `injection_log.query` | 只在"去掉标签后没有别的正文"时才采纳 `<user_query>`（`_only_tag_blocks` 闸） | `test_user_query_tag_inside_prose_does_not_truncate`：单标签与双标签两句都原样返回；变异：去掉闸 → 红 |
| R2-2 | Minor | 分母仍多算宿主控制消息：`data-role="error-recovery"` 剥壳后是英文样板句，被当成一轮（实测 1 条就让 6b7c2603 显示 50%、合计 75%） | 统一判定 `payload.is_user_turn`：`data-role` 不是 `user-context` 一律不算一轮，hook 也跳过；`coverage.py` 只用这一个函数 | `test_control_wrapper_is_not_a_user_turn` / `test_control_wrapper_is_skipped_by_the_hook`；实测分母 223 → **208**，近 2 天读数 4/4 = **100%**（原 75%） |

顺带把复审的残余风险 1 也修了：`connect()` 加可选 `busy_timeout_ms`，从建连接那一刻就生效
（`journal_mode = WAL` 的切换也要拿写锁，库还不是 WAL 时会等满 10s）。

**复验（R2 后）**：`ruff` 0 / `mypy` 0 / `pytest` **349 passed**。残余风险 2（migrate 耗时）
与 3（"前缀包装 + 正文在壳外"）已分别登记为"约 10M 行才撞线"与"已支持前缀形态"。

## 审查记录（P1.5a，独立会话执行）

原始报告 `.reviews/CODE-REVIEW-P1.5a-adapter-2026-11-11.md`（过程稿，不入库）。结论「修复后通过」，**C-1 / M-1 阻塞合并**。以下每条都有会红的用例或实跑输出。

| 编号 | 级别 | 问题 | 处理 | 验证证据 |
|---|---|---|---|---|
| C-1 | **Critical** | `_fetch_pool` 在 `project_id` 为 None 时**不加任何 scope 条件**，loose 视图等于全库视图：别的项目的 `scope=project` 条目、所有宿主的 `scope=host` 条目都会被召回注入。而 `deny_reason` 判它们"不可见"——两套口径分叉，P1 审查 M-2 在 scope 轴重演 | 口径下沉到 `nebula/core/viewer.py`（`store` 不该反向依赖 `recall`）：新增 `visibility_predicate` / `scope_predicate` 两个 SQL 片段，与 `deny_reason` 逐条对应；`_fetch_pool` 用它们拼条件，返回前再用 `deny_reason` 复核（只能再删不能补回，失败方向是少召回而非泄漏） | 复现脚本实跑：loose 查项目A / 宿主X 均 `[]`（修复前分别是 `['mem-1']` / `['mem-2']`）；新增 `test_loose_recall_does_not_leak_other_partitions`；反例：SQL 谓词恒真 → 16 条红；旧 `_fetch_pool` 全量视图+无复核 → 20 条红 |
| M-1 | **Major** | `scope=host` 写得到、召不回：项目视图谓词 `(scope='global' OR project_id=?)` 把 host 行（`project_id=NULL`）排除，recall 根本没有 host 维度 | 同一处修复加 host 分支；`recall` 新增 `viewer_host`，MCP/CLI 都传；`remember` 在写口要求 `scope=host` 必须带 `host` | `test_host_scope_is_not_in_project_view` 断言同宿主命中、异宿主不命中（修复前同宿主也是 `[]`）；实跑 myhost 条目在 `project_id=proj-B` 视图下由 `[]` → `['mem-3']`；反例：去掉 host 分支 → 4 条红 |
| m-2 | Minor | `deny_reason` 的 reason 带 owner 的 session id / project hash / host 名，经 `expand`/`explain` 回给模型 | 措辞只留维度名："visibility 不匹配（private 分区…）" / "scope 不匹配（属于另一个项目/宿主）" | 三条断言：reason 不含 `s-1`、`p-1`、`claude-code` |
| m-3 | Minor | `record_feedback` 不校验可见性，可对他人私有条目写 note；且"没有这条记忆"构成 id 存在性预言机 | `record_feedback` 新增 `viewer`，不可见与不存在**报同一句话**；MCP 传 `ctx.viewer` | `test_feedback_on_invisible_memory_looks_exactly_like_missing`：除 id 外措辞逐字一致，`feedback`/`events` 均为 0 行；`test_owner_can_still_give_feedback_on_own_private_memory` 保证没误杀 |
| n-4 | Nit | `pointer.has_block` 无调用方（死代码） | 删除 | ruff 无未使用告警 |
| n-5 | Nit | v4 两表用 `session`，`memories` 用 `session_id` | **不改**，与 `events` 对齐；记档待 P4 统一 | — |
| n-6 | Nit | 混合换行文件在改写时会被统一成多数换行 | **记档**：`install` 判定 `unchanged` 时不碰文件，只有确实要改块时才重写全文；已写进 `_read` 的 docstring | — |

**审查观察项**（不阻塞，登记备查）

1. `injection_log` / `feedback` 无保留策略——等 b 段数据量出来再定清理规则（2026-12-14 仍开放，见 F-7）。
2. `_latest_injection` 不按 host/session 过滤，反馈可能挂到别的 session 的注入上——只影响指标归因，报告口径注意。
3. 模型自报 `role="user"` 即可写 decision（INV6 靠工具描述约束，代码不拦）——B 档接受，P4 多 agent 接入前重估。**2026-12-14 已收口（F-3）**：MCP 默认只授予 agent，`role=user` 需宿主启动参数 `--allow-user-role`；`project_id` 也必须等于当前上下文。
4. `nebula.mcp` 从 spawn 时 cwd 推断项目——宿主以 home 为 cwd 启动时 git 项目会被判 loose；C-1 修复后读侧安全，写侧本来就退 global。

**修复后复验（2026-11-12）**：`ruff` 0 / `mypy --strict` 0（29 文件）/ `pytest` **262 passed** / `python -m build` 出 `0.0.3` wheel。新增 35 条用例（30 格一致性参数化 + C-1 反例 + M-1 正例 + m-2/m-3 断言）。

**复审（2026-11-12，独立会话）结论「通过」**，C-1 / M-1 / m-2 / m-3 / n-4 全部闭环，**R-8 正式收口**。复审对三条关键断言做了 mutation test（改坏实现看用例是否红）：只把 SQL 谓词改恒真 → 复核兜住不泄漏但一致性用例红；谓词与复核**双变异** → `['mem-1']` 泄漏复现、loose 用例变红；去掉 `record_feedback` 的 viewer 校验 → 反馈写入成功、用例变红。三条都咬合，不是"改断言让它绿"。

复审同时确认一处**行为变化**（规格对齐，非回归）：CLI `nebula recall` 不带 `--project` / `--host` 时，从"全库视图"变为"仅 global 分区"——§10.6 现在对 CLI 同样生效。本机要看全部用显式身份参数或 `expand --show-all`。

## 原 P1 口子（Q-1..Q-9）的收口

| ID | 处置 |
|---|---|
| Q-1 | **已收口**。`resolve_arbitration` 落 §9.3 三态终态；`merged` 显式拒绝（§9.3 未定义正文归属） |
| Q-2 | 不修。进程内单写者 + SQLite 事务串行化，真唯一写者是 P4 |
| Q-3 | **已完成**。`expand` / `explain` / `forget` / `pin` 全部落地 |
| Q-4 | **部分**。开了 weight（0.10）与 confidence（0.08）；时近性（0.14）有意不开，理由见设计文档附录 F.3 |
| Q-5 | **已收口**。归档/删除/复原与状态变更在同一事务里维护 FTS；500 轮用例断言 FTS 行数 = 活跃条数 |
| Q-6 | **已收口**。`events` 补 `scope` / `visibility`，v3 迁移按 `target` 回填，装回 append-only 触发器后仍拒绝篡改 |
| Q-7 | 未做。merge 升级正文后旧措辞仍不可单独查；严格双时间轴要把它落成 evidence 文本或历史行，等 P1.5 真实数据看是否值得 |
| Q-8 | **已收口**。命中写 `last_recalled` / `recall_count`，dormant 命中即唤醒；写仍经 `write_service` |
| Q-9 | **部分收口**。`BEGIN IMMEDIATE` 加有界重试（5 次 / 线性退避），只包"开事务"这一步；非瞬态错误当场抛（`attempts == 1` 断言）。但全量跑仍偶发（实测约 1/20，连跑 22 次里 1 次失败，当时机器同时在跑 build），根因未定位，CI 的 Linux 环境不复现。P4 daemon 成为唯一写者后可整层删掉 |

## P1 留下的口子（按优先级）

| ID | 事项 | 为什么 P1 不做 |
|---|---|---|
| R-1 | L3 写入管道（episode 切段）与由此而来的睡眠 ①②③ | 没有输入的处理是空转；等 P1.5 接宿主后按真实回合切 |
| R-2 | 复核队列与 `stale` 标记 | `stale` 要先有 confidence 下降的来源（删 L3 的传播），同样依赖 R-1 |
| R-3 | 孤立节点降权 | "孤立"口径未定（无 `derived_from` / 无 `evidence` / 入度 0）。P0 数据几乎全是孤立点，现在降权等于全库降权 |
| R-4 | 时近性因子 | 会惩罚长期有效的 decision，与 G1 冲突；`last_recalled` 数据太新 |
| R-5 | `resolution=merged` | §9.3 未定义合并后正文归属 |
| R-6 | 快照 JSON | P2 星图才消费 |
| R-7 | 半衰期分档表的真实校准 | 现为先验值，需要 P1.5 的召回日志 |
| R-8 | `explain` / `expand` 输出不按 viewer/scope 过滤；`events` 的分区列暂无读路径消费 | **已收口（P1.5a A-3）**。读路径与召回同一条谓词（§10.6）；v4 给 `events` 补了 `project_id`，连带数据一起过滤；CLI 留 `--show-all` 逃生口，MCP 不暴露 |

## 审查记录（P1，独立会话执行）

原始报告 `.reviews/CODE-REVIEW-P1-lifecycle-2026-11-11.md`（过程稿，不入库）。结论「修复后通过」，**M-1 / M-2 阻塞合并**。以下每条都有会红的用例或实跑输出，不采信"已修好"。

| 编号 | 级别 | 问题 | 处理 | 验证证据 |
|---|---|---|---|---|
| M-1 | **Major** | 裁决终态在"旧条胜出"时写出倒挂区间：`valid_to` 无条件取赢家 `valid_from`，观测条挑战 decision、用户裁 left 时得到 `valid_to < valid_from`，这条历史成了"从未成立"且被 INV3 触发器锁死 | **先改规格再改实现**：§9.3 新增「终态的区间几何」三档；`_retire_boundary` 按几何取边界（赢家更晚→赢家生效时刻；赢家更早→裁决时刻；缺失/异常→裁决时刻），硬约束 `valid_to >= 输家 valid_from` | repro A：loser `2026-05-02 → 2026-05-03`，`valid_to >= valid_from = True`；新增 `test_resolve_right_truncates_at_the_winner_start` 覆盖"新压旧"几何 |
| M-2 | **Major** | `explain._seat_blocker` 与召回自相矛盾：忽略 open 仲裁双注入、同档用 `seq` 定席（召回用综合分）、偷用 `now_ts()` 不接 `now` | 重写为 `_seat_check`：① 先查 open 对子，命中则豁免并给出"双注入例外"理由；② 时间基统一用传入 `now`；③ 同档只提示不拦（无查询语境算不出 relevance） | repro B：`explain(claim).recallable=True`，理由「与 mem-5 在 open 仲裁中：一席制双注入例外」；新增 3 条用例，其中 `test_explain_honours_double_injection...` 断言 explain 与 recall 结果同口径 |
| m-3 | Minor | `purge_expired` 预读在事务外、DELETE 不复核 status；并发 `restore` 后可能硬删刚复原的记忆 | 预读挪进 `BEGIN IMMEDIATE` 之后；DELETE 追加 `status='deleted' AND deleted_at <= cutoff` | purge 用例（29/31 天边界、先清外键）全绿 |
| m-4 | Minor | 记账阈值与 Q-8 口径不符：弱命中（0.10–0.25）已注入却不计 `recall_count` | 拆开两件事：`touch_recall(wake_ids=...)` 全量记账、仅达阈值者唤醒 | `test_recall_records_weak_hits_without_waking_them`：`recall_count=1` 且 `status` 仍 `dormant` |
| m-5 | Minor | 容量候选含 dormant、水位只数 active：最冷的几乎总是 dormant，先埋能唤醒的条目，active 不降、跨轮不收敛 | 候选池只取 `active`，并排除本轮将休眠/归档的条目，与水位口径一致 | `test_capacity_only_buries_active_rows_not_dormant`：3 条更冷的 dormant 一条不动，归档 3 条 active |
| n-6 | Nit | `except` 里 ROLLBACK 未判 `in_transaction`，SQLITE_FULL/IOERR 类错误会顶掉原始异常 | 加守卫 | 全量用例绿 |
| n-7 | Nit | `sweep_status` 的 `deleted` 分支无生产调用、无用例 | 补两条用例（正向落库 + 白名单拒绝） | `test_sweep_status_moves_rows_to_the_recycle_bin` / `..._rejects_targets_outside_the_whitelist` |
| n-8 | Nit | explain/expand 不按 viewer/scope 过滤；events 分区列暂无读路径消费 | 不改，与 U4/U8 口径一致 | 登记为 R-8 |
| m-9 | Minor | 同刻几何：§9.3 写"时刻相同 → 裁决时刻"，实现用 `>=`（含相等）走"赢家生效时刻"，得到零宽区间 `[t, t)`，丢掉"对子存续过"的记录 | 规格是对的，代码差一个字符：`>=` 改 `>`。同刻与"赢家更早"同归裁决时刻 | `test_resolve_same_moment_uses_the_decision_time`：同刻对子裁 left 得 `t → t+2d`；回退为 `>=` 时该用例变红（实跑：得到 `2026-05-01`，期望 `2026-05-03`） |
| m-10 | Minor | m-3 修复无回归用例（WORKFLOW ④"没有用例的修复视为未完成"） | 补用例的同时发现修复不完整：扫描后若条目被复原，`DELETE memories` 的条件会跳过它，但 links / arbitration / FTS 已按旧 id 删掉，留下"主体还在、却搜不到也没有关联"的不一致。补二次确认：只按"此刻仍是超期 deleted"的 id 清附属数据 | `test_purge_skips_rows_restored_after_the_scan`：扫描后注入一次 restore，断言 `purged=0`、状态 `active`、FTS 与 links 都还在；改成按扫描结果直接删时用例变红（实跑：`purged` 得到 1） |

**修复后复验（2026-11-11）**：`ruff` 0 / `mypy` 0（20 文件）/ `pytest` **180 passed** / 16 格路由表 **38 passed** / 仲裁三态 **8 passed** / `python -m build` 出 `nebula_memory-0.0.2` wheel。

第二轮复查（同日，独立会话）结论「通过」，两条 Minor 记档后已在本批收口：m-9（同刻几何差一个字符）、m-10（m-3 缺回归用例，补用例时顺带补了 `purge` 的二次确认）。

## 审查记录（P0 首轮，独立会话执行）

首轮结论「打回」，12 条发现全部处理；每条都有会红的用例：

| 编号 | 问题 | 处理 |
|---|---|---|
| C-1 | 包含关系把否定句判成补充：`禁用 GET 方法` 被 `用 GET 方法` merge 掉 | 加否定词判据，多出来的片段含 不/别/禁/勿/never/not 时不 merge，进路由 |
| M-2 | 幂等窗口不看 `status`/`valid_to`：A→B→A 会把第三次写入静默丢弃 | 幂等只认同槽位**当前有效**的行 |
| M-3 | 一席制只按 `fact_key` 分组，跨项目的同名键被合并成一席 | 席位 = (scope, project_id, fact_key) |
| M-4 | 组内有仲裁对子就整组放行，一个槽位开出 3 席 | 只保留仲裁对子，其余照常抢 1 席并给指针 |
| M-5 | `valid_to` 谓词没有可红断言（被一席制掩盖） | 补无 `fact_key` 的过期条用例 + 断言 `candidate_count` |
| M-6 | 同日回退 seq 会写出 `valid_to < valid_from` 的倒挂区间 | 按真实时刻比较，只有时刻相同才回退 seq（设计文档 9.3 同步修正） |
| m-7 | merge 丢细节、烧 seq | 超集时升级正文并重建 FTS；merge 归还 seq |
| m-8 | 幂等跨 visibility/session 合并，绕过 INV7 | 幂等与槽位查询都加 visibility/session 过滤 |
| m-9 | 项目视图把 `scope=host` 的条目一起捞进来 | 条件改为 `scope='global' OR project_id=?` |
| m-10 | `private` 但无 session 的条目谁都召回不到 | 写入时直接拒绝 |
| m-11 | merge 事件 payload 存了原文，审计表跨 scope 泄漏 | payload 只存 `incoming_hash` + 摘要 |
| n-12 | 注入格式缺「未验证」标记 | claim / hypothesis 一律带 `\|未验证` |

### 二轮审查（独立会话，结论「修复后通过」，阻塞项 M-1）

| 编号 | 问题 | 处理 |
|---|---|---|
| M-1 | 仲裁记账按 `fact_key` 全局复用：跨 session 的同名键共用一条仲裁、B 路由顶掉一侧后旧仲裁仍 open，新挑战对子**无任何记账**，召回静默消失 | schema v2（槽位列 + 槽位级 open 唯一索引）+ 复用前校验对子两侧仍 current + 过期对子自动终态（`resolution`=存续侧、`resolved_by=system:b-route`）；两个反例用例先红后绿 |
| m-1 | merge 升级正文后 `content_hash` 未同步 | 升级分支一并更新 hash；补断言 |
| m-2 | SQLite 版本下限未声明（`remove_diacritics 2` 需 ≥3.39） | README 注明 |
| m-3 | `pip-audit` 审计整个共享环境，本机永远无法复现"全绿" | CI 改为按 `pyproject.toml` 的 `dependencies` 判空：零依赖跳过（WORKFLOW ④ 原文即"有依赖后"），非空仍审；README 注明本机口径 |
| n-1 | 「未验证」标记无直接断言 | 补 `Hit.format_line` 用例 |
| n-2 | `status` 的"当前有效"用 `valid_to IS NULL`，把未来生效行算进来 | 改用候选池同款时间窗谓词 |
| n-3 | `supersede_new` 的 `supersedes` 边方向写反 | 改为 old→draft，补方向断言 |
| n-4 | `WriteResult.superseded` 在补录分支装自身 id，命名易误读 | 保留语义，注释写明是"本条已落历史" |

**观察项（已登记为口子，不在本批修）**

1. `recall` 不更新 `last_recalled` / `recall_count` → 9.2 晋升、9.5 衰减全依赖它（Q-8）。
2. 读路径席位分组不含 visibility/session，写路径路由含 → 跨分区同名键在召回时互相挤席（U8，与 U4 同类，需先定口径）。

## 待定（等数据，不排期）

| ID | 事项 | 等什么 |
|---|---|---|
| U4 | `private/shared` 分区粒度按 session 还是按角色 | 需要确认 reviewer 是否要看到 writer 的中间推理 |
| U6 | 是否值得做 `procedure` 通道（双门成本高） | 是否真的存在"被反复确认的工作流" |
| U7 | 注入信任度降到多少该告警 | P1.5 攒够 300 条注入记录后的负反馈率基线 |
| U8 | 召回的一席制要不要也按 `visibility` / `session_id` 分席 | 写路径的槽位是本分区内的，读路径分组目前只看 `(scope, project, fact_key)`：同一个共享事实与某个角色的私有片段会互相挤同一席。§9.4 字面可辩护，但多 agent 接入前必须定口径 |

## 已完成

| ID | 事项 | 提交 |
|---|---|---|
| D-1 | 调研 + 设计 v0.5（三轮评审 25 条全部处理） | `aa314cc` |
| D-2 | 研发流程规范 + CI 门禁落地 | `58b0d21` / `df29a9b` |
| D-3 | CI actions 升级至 v7，Node20 告警消除（PR #1） | `481e435` |
| D-4 | main 分支保护 ruleset 与小改动快车道（PR #2） | `01e3091` |
| P0-1 | schema v1 + 迁移执行器 + INV 触发器 | `0611c5a` |
| P0-2/P0-3 | 唯一写入口 + 9.3 冲突路由（纯函数）与 INV 断言 | `6232659` |
| P0-4 | FTS5 中文 2-gram + 两因子打分 + 一席制 | `fd4a86b` |
| P0-5 | CLI：init / remember / recall / status | `a32c557` |
| P0-6 | 设计文档 §8.1.1 回填实际 DDL + 同步门禁 | `903a0d4` |
| build | pyproject 与门禁配置（运行时零依赖） | `4de6c46` |
| review-1 | 首轮审查 12 条修复 | `dd4b40c` / `1061327` / `ab9eb70` |
| review-2 | 二轮审查 M-1（schema v2 + 仲裁槽位） | `451715a` / `76767ef` |
| ci | 零依赖时跳过 pip-audit | `427c644` |
| P1-1 | schema v3：生命周期时间戳 + 审计表分区列 | `2f1b90f` |
| P1-2 | 生命周期写口 + 可复用事务边界 | `317c354` |
| P1-3/P1-4 | 衰减与遗忘阶梯 + 睡眠维护周期 | `30df02b` |
| P1-5 | 召回记账 / 因子 / expand / explain | `9d26aaf` |
| P1-6 | CLI：explain / expand / forget / restore / pin / sleep | `cd1a8dc` |
| P1-7 | 500 轮膨胀测试 + hit@5 门槛收到 90% | `f38cf0d` |
| P1-8 | 设计文档附录 F + 版本号 0.0.2 | `5a5ab85` |
| review-3 | P1 审查闭环（M-1/M-2/m-3/m-4/m-5/n-6/n-7） | `b879772` |
| docs | 审查记录与 R-8 登记 | `2a4df13` |
| P1.5c | A 档自动召回（hook 注入）+ 两轮审查闭环（15 + 2 条） | `234bc33`（PR #12） |
