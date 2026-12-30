# PyGoat 校准报告

> 靶子 `adeyosemanputra/pygoat @ 2aa4cc1`，范围 `dockerized_labs` + `challenge/labs`。
> 本文按时间记录校准过程、失败与口径变化；各轮数字是各自当时的口径，不回改历史账。

## 第一轮（2026-12-05）

只切 `dockerized_labs` + `challenge/labs`：35 个文件 / 33 块 / 99 次调用（三席 × 33 块）。

## 结果

| 指标 | 值 |
|---|---|
| 指控总数 | 154（BLOCKER 20 · MAJOR 63 · MINOR 71） |
| 明牌类型级命中 | **15 / 17** 个 lab 找到设计漏洞类型 |
| 漏报 | SQL 注入、XSS 两个 lab |
| 盲区未进席位 | 2 个 `settings.py`（Python 切分 0 块，已单列，不计漏报） |
| 搁置清单 | 231 条（席位居里主动写下的「考虑过但不报」） |
| 覆盖声明 | 7 条（无指控的块也交卷，不装死） |

逐席分布：健壮性 74 · 安全 68 · 简洁 12。20 条 BLOCKER 全部出自安全席，
内容包括命令注入、eval、pickle 反序列化、YAML unsafe loader、路径穿越、SSRF、
XXE、SSTI、越权读全表（信用卡号/SSN）、无鉴权改口令与提权——与 PyGoat 的设计一致。

## 漏报分析

- `sql_injection_lab`：席位只报了 secret_key 与 MD5 存口令（MINOR），
  真正那条「f-string 拼 SQL 再 execute」没报。确定性扫描器事前也没抓到它
  （规则只认内联拼接），现在看**席位也没补上**——两者都没兜住。
- `xss_lab`：三条全是健壮性问题（Referer 注入 Location、超长输入），
  反射型 XSS 本身没报。
- 两个漏报都在 `security` 覆盖面内，说明 v2 技能里「注入」与「模板/输出编码」
  这一档需要补判别线索（例如「用户输入进了模板/响应体」→ 报）。

## 与 known 的行号关系

行号普遍对得上（多数最近行距 0–7），但有三类漂移要认：

1. 同一类漏洞的**不同 sink**：`dataexposure/views.py` 报的是 L141 的越权读全表，
   known 写的是 L46 的 generate_api_key —— 都对，点位不同。
2. 生成代码/大文件的**行号整体偏移**：`xss_lab` 的 known 是 L43，指控落在 L100+。
3. 席位报的**行号范围**（起-止）比单点更宽，严格 ±8 匹配会判假漏报。

## 首轮后的改进（后续已落地）

1. `SQL` 与 `XSS` 两处补进 `security.md` 的判别清单，再跑一轮看是否补上。
2. 稳定靶子第二轮：固定 seats.json（本次健壮性席用 deepseek-v4-pro 顶替 kimi，
   因 kimi 并发限 1、单次 115s；换回 kimi 的结果要与本轮分开记）。
3. `settings.py` 0 块盲区：修 Python 切分（与 Go/Java 同形兜底），修完把两条答案
   计入命中率。

## 第二轮（2026-12-05 01:45，全部走 TokenRhythm 同一端点）

席位：健壮性 qwen3.8-flash · 安全 deepseek-v4.1-flash · 简洁 glm-5.3-flash，
timeout 300s，块级缓存开启（第二轮重跑只有失败块付费：22 次付费 + 62 次缓存命中）。

| 指标 | 第一轮 | 第二轮 |
|---|---|---|
| 指控 | 154 | **247**（robustness 136 · security 80 · simplicity 31） |
| 阻断/严重/一般 | 20 / 63 / 71 | 24 / 121 / 102 |
| 类型级命中 | 15/17（技能未补 SQL/XSS） | **19/19 可判条目全中** |
| 失败调用 | 37 | 15 |

- 5 个「未命中」是匹配器问题：known.md 里它们是「全文设计性」条目、没有可对的关键词，
  但每个文件都有 5–11 条指控（如 dataexposure/views.py 11 条）。
- SQL 注入本轮补上（超时重跑后由 security 席抓到）。
- 成本：本轮付费约 ¥1（22 次调用、39k 输入 / 369k 输出；输出大头是 qwen 的推理 token）。
- 教训：flash 级模型推理 token 多、单次 85–150s，timeout 必须给 300s，否则大量超时。

## 质证轮（2026-12-05 02:00）

按块分组，仲裁席（deepseek-v4.1-flash）对每组指控逐条裁定，一次看「整块原文 + 该块全部指控」：

| | 条数 |
|---|---|
| 送审 | 247 |
| 维持 | **204** |
| 驳回 | 30 |
| 合并（重复） | 13 |

判决书最终口径：维持 204（阻断 25 · 严重 77 · 一般 100 · 提示 2）。
实现：`adjudicate.py`，按块并发（6 路），裁定走同一套缓存；33 组约 ¥0.15。

## 盲区已修（2026-12-05，auditx-ocr-bridge PR #29）

Python 切分 0 块兜底合入 bridge main 后重切 PyGoat 子集：**33 块 → 39 块**，
sensitive_data_lab/settings.py 从 0 块变成 1 块（SECRET_KEY / DEBUG 两条答案
现在进得了席位）。上面 204 条的终审判决书是在修复**之前**跑的，所以不含这两条；
补跑该文件 3 次调用（约 ¥0.1）即可把它算进命中率；该补跑于 2026-12-31 完成，见下节。

## `settings.py` 补跑（2026-12-31）

靶子不变（`PyGoat@2aa4cc1`），用 `--only settings.py --seats seats.json` 重切并开庭。
两份以前 0 块的配置这次都进了席位：`pygoat/settings.py` 1 块、
`dockerized_labs/sensitive_data_exposure/sensitive_data_lab/settings.py` 1 块；
切块失败 0、未解析 0、跳过 0。席位配置同第二轮固定三家 flash：
robustness `qwen3.8-flash`、security `deepseek-v4.1-flash-1017`、simplicity `glm-5.3-flash`。

首次调度 6 次席位调用，5 次返回，simplicity 对 `pygoat/settings.py` 的请求
`read timed out`；5 席回包经质证得到 12 条维持。**同一命令重跑一次**（块级缓存命中 5 次），
只把超时的 simplicity 那一次重调成功（168.4 秒），最终六次席位调用都有完整回包、0 错误。

| 项 | 结果 |
|---|---|
| 文件 / 块 | 2 / 2 |
| 成功席位调用 | 6 / 6（最终一轮含 5 次缓存命中；超时的那次重调成功） |
| 原始指控 | 16（robustness 7 · security 7 · simplicity 2） |
| 质证 | 维持 15 · 驳回 1 · 合并 0 |
| 最终判决口径 | 阻断 0 · 严重 6 · 一般 8 · 提示 1 |

两份 `settings.py` 的已知答案都进了最终维持清单，由 security 席报出、均为 **严重（MAJOR）**：

| 文件 | 答案 | 最终状态 |
|---|---|---|
| `dockerized_labs/sensitive_data_exposure/sensitive_data_lab/settings.py` | `SECRET_KEY` 硬编码（:8）、`DEBUG=True`（:11）；同席另报 `ALLOWED_HOSTS=["*"]`（:13）维持 | 3/3 维持 |
| `pygoat/settings.py` | `SECRET_KEY` 明文（:23）、`DEBUG=True`（:28） | 2/2 维持 |

该轮唯一被驳回的是 `pygoat/settings.py:198-206` 的父域 cookie 共享指控（security），
不影响上述已知答案。`settings.py` 0 块盲区到此补齐；这 2 个文件的 15 条维持项是
补跑结果，不回填、不改写第二轮全量 247→204 的历史账。

## 收尾真跑：materials 喂仲裁 + 一键链（2026-12-31 夜）

接入 materials 证据（`adjudicate.py` 补丁）：`adjudicate.py` 按文件把 `materials/scanner-evidence.jsonl` 的确定性扫描命中附进仲裁输入，
`ARBITER_SKILL` 加一条「扫描证据可核对跨块事实；未命中不等于不存在，不许仅凭未命中驳回」。
`tools/` 收进 `build_materials.py`、`seal_court_case.py`（v2.1）、`run_court_chain.py`。

真跑 `run_court_chain.py PyGoat --only settings.py`（真实席位 key 经环境变量传入；三席 6 次调用全部命中 12-31 缓存、0 错误；
仲裁 2 组用新提示 + 扫描证据 → 新付费 2 次仲裁调用）。`build_materials.py` 对 2 文件覆盖 2/2、命中 5 条
（两份 `settings.py` 的 SECRET_KEY / DEBUG、一份 `ALLOWED_HOSTS=["*"]`，行号全对），仲裁 `reason` 里可见引用了
「扫描命中 secret-literal / debug-true」。

| 项 | 12-31 早先补跑（无扫描证据提示） | 本轮（新提示 + materials） |
|---|---|---|
| 质证 | 维持 15 · 驳回 1 · 合并 0 | **维持 12 · 驳回 4 · 合并 0** |
| 最终维持 | 严重 6 · 一般 8 · 提示 1 | 严重 6 · 一般 6 |
| 封存 | — | 40 事件 / 16 findings / 维持 12 / 合并 0 · reject · 验证器 V1–V11 绿 rc=0 · `no_quote_anchor` 0 |

新驳回的三条：`pygoat/settings.py:179` 的 `SECRET_COOKIE_KEY`（块内无使用点，无法证明用于 cookie 签名）；
`sensitive_data_lab/settings.py:58-63` 的 SQLite 只读挂载与多进程锁两条（依赖原文不具备的部署假设）。
其余条目维持或调级；已知答案仍在：两份 settings 的 SECRET_KEY、DEBUG 均维持 MAJOR，`ALLOWED_HOSTS=["*"]` 维持。
说明：这 12 条是**新提示下的新一轮质证**（不是静默改写）——12-31 早先 15 条的补跑记录与 12-05 全量 204 的账照旧。
