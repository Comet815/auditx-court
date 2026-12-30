# AuditX Court

![test](https://github.com/Comet815/auditx-court/actions/workflows/ci.yml/badge.svg)

**English** · [中文](README.md)

**A "small-claims court" for code review: a repository goes in, a verdict comes out.**

Not another scanner. The court does not hunt for bugs itself — it seats three models over the
same chunked code, has each of them file findings independently, then cross-examines the
findings block by block (sustain / overrule / merge). The verdict keeps only sustained items,
each with its file, line numbers, evidence, and the cross-examination reasoning. When a signed
ledger and an independent verifier are in play, the whole chain can be sealed into an
auditable, signature-verifiable record.

---

## The three seats

| Seat | What it looks for |
|---|---|
| `robustness` | Whether the code falls apart under someone else's environment, data, or call patterns: failure paths, boundaries, environment assumptions, resources, concurrency, half-finished states |
| `security` | Injection, authentication and sessions, access control, sensitive data, cryptographic misuse, deserialization, SSRF, configuration surface; the only seat that consumes deterministic scanner evidence |
| `simplicity` | Verbosity, dead code, commented-out legacy configuration, duplication and roundabout constructions |

Each seat = one OpenAI-compatible endpoint + a model name + a key read from an environment
variable; vendors can be mixed freely. Seat skills are plain-text rules
([`skills/`](skills/)) — auditable and replaceable.

## How it works

```
repo ──▶ chunking (auditx-ocr-bridge) ──▶ three seats, blind review ──▶ cross-examination (per-block arbitration) ──▶ verdict.md
                                                                          │                                          │
                                                                 materials scanner evidence              dossier.py (by module / file / line)
                                                                          │
                                                                          ▼
                                     sealing (tools/seal_court_case.py → auditx-core signed ledger)
                                     ──▶ external verifier (auditx-verifier, V1–V11) ──▶ verdict rendered from the ledger
```

- **Chunking**: reuses the chunkers from [auditx-ocr-bridge](https://github.com/Comet815/auditx-ocr-bridge) (Python / JS / TS / Vue / Go / Rust / Java). This repository does not grow a second set.
- **Blind review**: each seat reads the chunks and files findings without seeing the others' conclusions; a block-level cache means the same block + model + temperature + skill text is only ever called once.
- **Cross-examination**: `adjudicate.py` hands the arbiter seat, per block, the full block text plus every finding on it, and rules on each one: `sustain` / `overrule` / `merge`. The optional `materials/scanner-evidence.jsonl` (deterministic scanner hits) is attached to the arbiter's input per file — it is a list of facts, not a seat's opinion; a scanner miss does not mean there is no problem.
- **Verdict**: `verdict.md` is a flat list ordered by severity (a quick read of a single case); `dossier.py` archives one or more final case files by "module → file → line number", with a master index and entry numbers, and can bind several volumes side by side.
- **Ledger and verification**: the hash-chained, Ed25519-signed ledger engine lives in `auditx-core`; the independent re-checker is [auditx-verifier](https://github.com/Comet815/auditx-verifier) (zero shared logic).

## Quick start

Requirements: Python 3.10+ (this repository uses only the standard library; tested on 3.15). Chunking needs a sibling `auditx-ocr-bridge` and its parsing dependencies.

```pwsh
git clone https://github.com/Comet815/auditx-court
git clone https://github.com/Comet815/auditx-ocr-bridge      # place it next to auditx-court
python -m pip install tree_sitter tree_sitter_javascript tree_sitter_typescript tree_sitter_go tree_sitter_rust tree_sitter_java

cd auditx-court
cp seats.example.json seats.json        # edit base_url / model / key_env
$env:COURT_API_KEY = "<your-api-key>"        # the env var named by key_env in seats.json

python court.py <repo-path> --out .cases/demo --seats seats.json
```

- `AUDITX_BRIDGE`: the bridge directory (default `../auditx-ocr-bridge`).
- `COURT_CACHE`: the block-level cache directory (default `~/.court-cache`); re-running the same case does not pay twice — only failed or timed-out calls are retried.
- `COURT_MOCK=1`: an offline dry run that exercises the pipeline without touching the network.
- Common options: `--only "substr1,substr2"` (limit scope by path substring, to control cost), `--workers` (concurrency), `--max-lines` (passed through to the chunker, default 160), `--limit N` (cap the number of calls, for smoke runs; the output is incomplete), `--skills-dir`, `--no-adjudicate`, `--seats` (omit it to only chunk).
- Exit codes: `0` normal; `1` chunker errors occurred; `2` a problem with the arguments / bridge / seats / source path.

### Outputs (`<out>/`)

| File | Contents |
|---|---|
| `index.json` | The reviewed repository, totals (files / blocks / failed / unparsed / skipped / chunker_error), and one row per file |
| `chunks/<slug>/` | Each file's chunk files and `manifest.json` (line ranges, symbols, body_start) |
| `findings.jsonl` | Raw findings: `seat` `model` `file` `block` `line` `claim` `severity` `lines` `evidence` `category` `evidence_fed` … |
| `seat_log.jsonl` | Every seat call: duration, usage, cache hit or not, errors |
| `coverage.jsonl` | Each seat's coverage statements (may be empty) |
| `deferrals.txt` | The "deferred" list written by the seats (considered, but not reported) |
| `adjudicated.jsonl` | The cross-examination result for every finding: `_id` (= the finding's 1-based line number in findings.jsonl), `ruling`, `final_severity`, `reason`, and `into` when the ruling is `merge` |
| `verdict.md` | The verdict (sustained items only, at their final severities) |

`--out` is wiped and rebuilt on each run; only an existing `materials/` directory is preserved (an evidence pack placed there from outside is never deleted by a re-run).

### The dossier (the human-readable version)

```pwsh
python dossier.py .cases/demo -o dossier.md
python dossier.py <case-A> <case-B> -o combined.md     # adjudicated.jsonl files can also be fed directly
```

Modules are ordered by "blockers → majors → entry count", files by path within a module, and entries by source line number within a file; entries are numbered globally from `#001`. Only entries with `ruling == "sustain"` in `adjudicated.jsonl` are read, at their `final_severity`. Binding several volumes is archival only — nothing is re-judged, and no volume's historical record is rewritten.

### The materials evidence pack and the one-click chain

```pwsh
python court.py <repo> --only settings.py --out .cases/demo     # chunk first, to get index.json
python tools/build_materials.py .cases/demo                     # writes .cases/demo/materials/ (full coverage; fails if incomplete)
python tools/run_court_chain.py <repo> --only settings.py --out .cases/demo --sealed-out .cases/demo-sealed `
    --seats seats.json --court . --core ../auditx-core --verifier ../auditx-verifier --workers 10
```

- `tools/build_materials.py`: a deterministic scan over the full file set in `index.json` (secret literals, DEBUG, wildcard ALLOWED_HOSTS, eval/exec, SQL string concatenation, shell execution, unsafe deserialization, csrf_exempt, mark_safe, weak hashes, and more), producing `materials/scanner-evidence.jsonl`, `coverage.json` (expected / actually covered / missing; a non-zero exit code if anything is missing), and `README.md`.
- `tools/seal_court_case.py`: seals a case's outputs into auditx-core's `review-ledger/0.5` signed ledger (CASE_OPEN → SEAT_GRANTED → FINDING → SCAN_DONE → VERDICT → CASE_FROZEN), then runs `auditx-verifier` over it (V1–V11) and renders the verdict from the ledger with `auditx-core/render_verdict.py`. The reviewed originals are taken byte-for-byte from the `source` recorded in `index.json` (`--artifact-root` can point elsewhere). Exit codes: `0` success; `1` failure; `2` unmet preconditions / not cross-examined; `3` zero findings, nothing to seal. `run_summary.json` records the sealing time, the mappings, `no_quote_anchor`, and more. **Requires `auditx-core` (not published with this repository) and `auditx-verifier` (public); running the court, the verdict, the dossier, and the evidence pack does not need them.**
- `tools/run_court_chain.py`: the one-click chain `court.py → seal`: pre-flight checks of the key variables (names only), court exit-code mapping, and zero findings treated as a normal close. The chain does not generate materials itself; to feed the arbiter, run the producer first (a re-run preserves `materials/`).
- `tools/score_known.py`: scores `findings.jsonl` against a hand-built answer key of known findings — hits, misses, and to-be-judged (for calibration).

## Calibration (PyGoat)

Target: `adeyosemanputra/pygoat @ 2aa4cc1`, reviewing only `dockerized_labs` + `challenge/labs` (35 files). The full process, the numbers, and the failures are recorded in [`docs/CALIBRATION-pygoat-1.md`](docs/CALIBRATION-pygoat-1.md). Summary:

- Round one (rough models + v2 skills): 154 findings; 15 of 17 labs had their designed vulnerability classes found; SQL injection and XSS were missed.
- With skill hints added and pure flash-tier models in round two: 247 findings, 19/19 judgeable answer-key entries hit; after per-block cross-examination: **204 sustained · 30 overruled · 13 merged**, for a final 204 (25 BLOCKER · 77 MAJOR · 100 MINOR · 2 INFO).
- After the `settings.py` zero-chunk blind spot was fixed, the two files were re-run: 15 sustained (SECRET_KEY / DEBUG / `ALLOWED_HOSTS=["*"]` among them, all MAJOR); the combined dossier of 219 entries is produced by the dossier tool.
- Finally, with `materials` scanner evidence wired in, the same case was re-run: 12 sustained · 4 overruled (a stricter arbiter — 3 new overrules and several severity changes; every known answer still sustained); sealed into the ledger at 40 events / 16 findings, verifier V1–V11 all green. This is recorded as a new round; historical records are not rewritten.

**Limits (please know them up front)**:

- This is one calibration round, not proof that the court reviews all code equally well. Hit rates have not been measured to the same depth across all languages and defect types.
- Models miss things, file false positives, and cite wrong line numbers: cross-examination, evidence-anchor checking (`no_quote_anchor` flags weak-anchor entries that could only be sealed as references), and the independent verifier are guardrails, not a guarantee of zero errors; the verdict does not replace human review.
- No deep investment in security-scanning rules: the deterministic scan is a checkable evidence input only. It does not impersonate a seat's opinion, and it is not a complete SAST.
- Sealing (`seal_court_case.py`) anchor-checks only the entries that enter the ledger; it is not an endorsement of the conclusions' correctness.

## Tests

```pwsh
python tests/test_court.py                 # chunking / index / mock court session / evidence fed to the security seat only / cache / materials preserved across re-runs
python tests/test_dossier.py               # multi-volume binding: sustained only, ordered by line number, _id and entry numbers continuous
python tests/test_adjudicate_materials.py  # materials scanner evidence enters the arbiter input per file; no-pack behaviour identical to before
```

`tests/test_court.py` needs a sibling `auditx-ocr-bridge` and the tree-sitter parsing dependencies (see Quick start); the other two need neither network nor models.

## Layout

```
court.py                  entry point: chunk → court session → cross-examination → verdict.md
seats.py                  seat calls, block-level cache, concurrency gate, parsing, seat_log / coverage / deferrals
adjudicate.py             the cross-examination round (per-block arbitration); consumes materials/scanner-evidence.jsonl
verdict.py                single-case verdict (Markdown)
dossier.py                dossier: module → file → line number, master index + entry numbers, multi-volume binding
skills/*.md               the three seats' skills (plain-text rules)
seats.example.json        seat configuration template (copy to seats.json; never committed)
tools/build_materials.py  materials evidence-pack producer + coverage gate
tools/seal_court_case.py  case outputs → auditx-core signed ledger → auditx-verifier → verdict rendered from the ledger
tools/run_court_chain.py  the court.py → seal one-click entry point
tools/score_known.py      answer-key hit scoring (for calibration)
docs/CALIBRATION-pygoat-1.md  the PyGoat calibration report (including failures and changes of convention)
tests/                    three minimal regression suites
```

## License

[MIT](LICENSE) © 2026 青北鹿 (Qingbeilu)
