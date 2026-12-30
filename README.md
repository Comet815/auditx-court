# AuditX Court

![test](https://github.com/Comet815/auditx-court/actions/workflows/ci.yml/badge.svg)

**中文** · [English](README.en.md)

**代码审查的「小额法庭」：仓库进去，判决书出来。**

不是又一个扫描器。法庭不自己找漏洞——它开三席，让三个模型对着同一份切好的代码各自出指控，
再按块互相质证（维持 / 驳回 / 合并），判决书只收维持项，每条带文件、行号、证据与质证理由。
有签名账本和独立验证器时，整条链可以封存成可复核、可验签的审计记录。

---

## 三席

| 席位 | 职责 |
|---|---|
| `robustness` 健壮性席 | 这段代码换到别人的环境、数据、调用方式下会不会烂掉：失败路径、边界、环境假设、资源、并发、半成品状态 |
| `security` 安全席 | 注入、认证与会话、访问控制、敏感数据、密码学误用、反序列化、SSRF、配置面；唯一消费确定性扫描证据的席 |
| `simplicity` 简洁席 | 冗长、无用代码、注释掉的旧配置、重复与绕路 |

每席 = 一个 OpenAI 兼容端点 + 模型名 + 读环境变量的 key；可以混厂商。席位技能是纯文本规则
（[`skills/`](skills/)），可审计、可替换。

## 流程

```
仓库 ──▶ 切分（auditx-ocr-bridge）──▶ 三席盲审 ──▶ 质证（按块仲裁）──▶ 判决书 verdict.md
                                                        │                     │
                                               materials 扫描证据      案卷化 dossier.py（按模块/文件/行号）
                                                        │
                                                        ▼
                                   封存（tools/seal_court_case.py → auditx-core 签名账本）
                                   ──▶ 包外验证器（auditx-verifier，V1–V11）──▶ 从账本渲染裁决书
```

- **切分**：复用 [auditx-ocr-bridge](https://github.com/Comet815/auditx-ocr-bridge) 的 chunker（Python / JS / TS / Vue / Go / Rust / Java），本仓不写第二套。
- **盲审**：三席各自读块出指控，互相看不到对方结论；块级缓存（同块 + 同模型 + 同温度 + 同技能文本只调一次）。
- **质证**：`adjudicate.py` 按块把整块原文 + 该块全部指控交给仲裁席，逐条裁定 `sustain` / `overrule` / `merge`；
  可选的 `materials/scanner-evidence.jsonl`（确定性扫描命中）会按文件附进仲裁输入——它是事实清单，不是席位意见；未命中不等于没问题。
- **判决书**：`verdict.md` 按严重度平铺（单案速览）；`dossier.py` 把一份或多份终审案卷按「模块 → 文件 → 行号」归档，带总索引与条目编号，可并排合卷。
- **账本与验证**：哈希链 + Ed25519 账本引擎在 `auditx-core`，独立复核器在 [auditx-verifier](https://github.com/Comet815/auditx-verifier)（零共享逻辑）。

## 快速开始

要求：Python 3.10+（本仓只用标准库；测试于 3.15）。切块需要同级的 `auditx-ocr-bridge` 与其解析依赖。

```pwsh
git clone https://github.com/Comet815/auditx-court
git clone https://github.com/Comet815/auditx-ocr-bridge      # 放在 auditx-court 的同级目录
python -m pip install tree_sitter tree_sitter_javascript tree_sitter_typescript tree_sitter_go tree_sitter_rust tree_sitter_java

cd auditx-court
cp seats.example.json seats.json        # 改 base_url / model / key_env
$env:COURT_API_KEY = "<你的 key>"        # 名称对应 seats.json 的 key_env；key 不进仓

python court.py <仓库路径> --out .cases/demo --seats seats.json
```

- `AUDITX_BRIDGE`：bridge 目录（默认 `../auditx-ocr-bridge`）。
- `COURT_CACHE`：块级缓存目录（默认 `~/.court-cache`）；重跑同一案卷不重复付费，只有失败/超时的调用会重试。
- `COURT_MOCK=1`：离线空跑，只验管线不碰网络。
- 常用参数：`--only "子串1,子串2"`（按路径子串限定范围，控成本）、`--workers`（并发）、`--max-lines`（透传分块器，默认 160）、
  `--limit N`（只调 N 次，冒烟用；产物不完整）、`--skills-dir`、`--no-adjudicate`、`--seats`（不给只切块）。
- 退出码：`0` 正常；`1` 有 chunker 异常；`2` 参数 / bridge / seats / 源路径问题。

### 产物（`<out>/`）

| 文件 | 内容 |
|---|---|
| `index.json` | 被审仓库、totals（files / blocks / failed / unparsed / skipped / chunker_error）、每文件行 |
| `chunks/<slug>/` | 各文件的块文件与 `manifest.json`（行范围、符号、body_start） |
| `findings.jsonl` | 原始指控：`seat` `model` `file` `block` `line` `claim` `severity` `lines` `evidence` `category` `evidence_fed` … |
| `seat_log.jsonl` | 每次席位调用：耗时、usage、缓存命中与否、错误 |
| `coverage.jsonl` | 各席的覆盖声明（可为空） |
| `deferrals.txt` | 席位居里写下的「搁置」清单（考虑过但不报） |
| `adjudicated.jsonl` | 每条指控的质证结果：`_id`（= findings 的 1 基行号）、`ruling`、`final_severity`、`reason`、`merge` 时带 `into` |
| `verdict.md` | 判决书（只收 sustain，严重度取终审值） |

`--out` 会被清空重建，只保留已有的 `materials/`（外部放进去的证据包不会被重跑清掉）。

### 案卷化（给人读的版本）

```pwsh
python dossier.py .cases/demo -o 案卷.md
python dossier.py <案卷A> <案卷B> -o 合卷.md     # 也可直接喂 adjudicated.jsonl
```

模块按「阻断数 → 严重数 → 条数」排，模块内按路径，同一文件内按源码行号从上到下；条目全局连编 `#001` 起；
只读 `adjudicated.jsonl` 里 `ruling=="sustain"` 的条目，严重度取 `final_severity`。多卷只是并排归档，不重裁、不改写各卷历史账。

### materials 证据包与一键链

```pwsh
python court.py <仓库> --only settings.py --out .cases/demo     # 先切块得 index.json
python tools/build_materials.py .cases/demo                     # 写 .cases/demo/materials/（全覆盖，不全会失败）
python tools/run_court_chain.py <仓库> --only settings.py --out .cases/demo --sealed-out .cases/demo-sealed `
    --seats seats.json --court . --core ../auditx-core --verifier ../auditx-verifier --workers 10
```

- `tools/build_materials.py`：按 `index.json` 的文件全集做确定性扫描（密钥字面量、DEBUG、通配符 ALLOWED_HOSTS、eval/exec、SQL 拼接、shell 执行、不安全反序列化、csrf_exempt、mark_safe、弱哈希等），
  产出 `materials/scanner-evidence.jsonl`、`coverage.json`（应覆盖 / 实覆盖 / 缺失；有缺失退出码非 0）、`README.md`。
- `tools/seal_court_case.py`：把开庭产物封存进 `auditx-core` 的 `review-ledger/0.5` 签名账本（CASE_OPEN → SEAT_GRANTED → FINDING → SCAN_DONE → VERDICT → CASE_FROZEN），
  随后调 `auditx-verifier` 复跑 V1–V11、用 `auditx-core/render_verdict.py` 从账本渲染 `裁决书.md`；被审原件按 `index.json` 的 `source` 取原字节（`--artifact-root` 可指路）。
  退出码：`0` 成功；`1` 故障；`2` 前置条件 / 未质证；`3` 0 条指控无内容可封存。`run_summary.json` 记封存时间、映射、`no_quote_anchor` 等。
  **需要 `auditx-core`（未随本仓发布）与 `auditx-verifier`（公开）；只走进庭 / 判决书 / 案卷化 / 证据包不需要它们。**
- `tools/run_court_chain.py`：一键串 `court.py → seal`：预检 key 变量（只报变量名）、court 退出码映射、0 条指控按正常收工。一键链本身不生成 materials，要喂仲裁先跑 producer（重跑会保留 `materials/`）。
- `tools/score_known.py`：拿人工整理的明牌答案给 `findings.jsonl` 做命中/漏报/待判打分（校准用）。

## 校准（PyGoat）

靶子 `adeyosemanputra/pygoat @ 2aa4cc1`，只审 `dockerized_labs` + `challenge/labs`（35 个文件）。完整过程、数字与失败都记在
[`docs/CALIBRATION-pygoat-1.md`](docs/CALIBRATION-pygoat-1.md)。摘要：

- 首轮（粗模型 + v2 技能）：154 条指控，17 个 lab 里 15 个找到设计漏洞类型；漏了 SQL 注入与 XSS。
- 补技能线索 + 换纯 flash 级模型第二轮：247 条指控，可判条目 19/19 命中；按块质证后 **维持 204 · 驳回 30 · 合并 13**，
  终审 204 条（阻断 25 · 严重 77 · 一般 100 · 提示 2）。
- `settings.py` 0 块盲区修好后补跑两文件：15 条维持（其中 SECRET_KEY / DEBUG / `ALLOWED_HOSTS=["*"]` 均为 MAJOR）；合卷 219 条见案卷化工具。
- 收尾接入 `materials` 扫描证据后同一案重跑：维持 12 · 驳回 4（仲裁更严，新增驳回 3 条并有多条调级；已知答案仍全部维持）；
  封存账本 40 事件 / 16 findings，验证器 V1–V11 全绿。这被记作新一轮，不回改历史账。

**边界（请你先知道）**：

- 这是一轮校准，不是「已证明能审所有代码」。未对全部语言与全部缺陷类型做同等深度的命中率统计。
- 模型会漏、会误报、会给错行号：质证、证据锚点核对（`no_quote_anchor` 会标出只能以 ref 入账的弱锚条目）与独立验证器是护栏，不保证零错误；判决书不替代人工复核。
- 不往安全扫描规则深挖：确定性扫描只作为可核对的证据输入，不冒充席位意见，也不是完整 SAST。
- 证据封存（`seal_court_case.py`）只对进入账本的条目做锚点核对，不等于对结论正确性的背书。

## 测试

```pwsh
python tests/test_court.py                 # 切块 / index / mock 开庭 / 证据只喂安全席 / 缓存 / 重跑保留 materials
python tests/test_dossier.py               # 多卷合卷：只收维持、按行号排、_id 与编号连续
python tests/test_adjudicate_materials.py  # materials 扫描证据按文件进仲裁输入、无包行为同旧版
```

`tests/test_court.py` 需要同级的 `auditx-ocr-bridge` 与 tree-sitter 解析依赖（见「快速开始」）；另两个不需要网络或模型。

## 目录

```
court.py                  入口：切块 → 开庭 → 质证 → verdict.md
seats.py                  三席调用、块级缓存、并发闸、解析、seat_log/coverage/deferrals
adjudicate.py             质证轮（按块仲裁），消费 materials/scanner-evidence.jsonl
verdict.py                单案判决书（Markdown）
dossier.py                案卷化：模块 → 文件 → 行号，总索引 + 条目号，可多卷合卷
skills/*.md               三席技能（纯文本规则）
seats.example.json        席位配置样板（复制成 seats.json，不进仓）
tools/build_materials.py  materials 证据包 producer + 覆盖门禁
tools/seal_court_case.py  开庭产物 → auditx-core 签名账本 → auditx-verifier → 从账本渲染裁决书
tools/run_court_chain.py  court.py → seal 一键入口
tools/score_known.py      明牌命中打分（校准用）
docs/CALIBRATION-pygoat-1.md  PyGoat 校准报告（含失败与口径变化）
tests/                    三套最小回归
```

## 许可

[MIT](LICENSE) © 2026 青北鹿 (Qingbeilu)
