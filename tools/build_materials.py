#!/usr/bin/env python3
"""build_materials.py — 法院 materials/ 证据包：确定性扫描 + 覆盖门禁。

背景（PyGoat 校准的教训）：materials/ 是外部放进案卷目录的证据包，
质证时供仲裁席核对跨块事实。那一轮 scanner 证据只覆盖了 26 个文件、
且没喂到仲裁席——覆盖不全还看不出来。本脚本把两件事钉死：

1. 覆盖以案卷 index.json 的文件全集为准：逐个文件扫，coverage.json 写明
   应覆盖 / 实覆盖 / 缺失；有缺失退出码非 0，半覆盖不许静默过关。
2. 证据是确定性扫描命中（文件、行号、原文行），不是模型意见：
   仲裁席拿到的是可复核的事实清单。

扫描面（明牌模式，命中即记；不命中不代表没问题，scanner 只报它看得见的）：
  - 密钥/口令/token 字面量赋值
  - DEBUG = True、ALLOWED_HOSTS 通配符
  - eval / exec / __import__ 动态执行
  - SQL 字符串拼接（execute/format/+）
  - subprocess / os.system / shell=True
  - pickle / marshal 反序列化、yaml.load 无 SafeLoader
  - csrf_exempt、mark_safe、autoescape off
  - 弱哈希 md5 / sha1 用于口令语境

用法：
  python build_materials.py <案卷目录> [--source <原仓根>] [--out <materials目录>]
  --source 缺省取 index.json 的 source；--out 缺省 <案卷>/materials。
产物：scanner-evidence.jsonl（每命中一行）、coverage.json、README.md。
退出码：0 = 覆盖完整；1 = 有文件缺失或读不了；2 = 参数/案卷不合规。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("secret-literal", re.compile(
        r"""(?i)\b(secret|secret_key|password|passwd|pwd|api[_-]?key|access[_-]?token|auth[_-]?token)\b\s*[:=]\s*['"][^'"]{3,}['"]""")),
    ("debug-true", re.compile(r"\bDEBUG\s*=\s*True\b")),
    ("allowed-hosts-wildcard", re.compile(r"""ALLOWED_HOSTS\s*=\s*\[[^\]]*['"]\*['"]""")),
    ("dynamic-exec", re.compile(r"\b(eval|exec|__import__)\s*\(")),
    ("sql-concat", re.compile(
        r"""(?i)(execute|executemany|cursor\.execute)\s*\([^)]*(\+|%|\.format\s*\()""")),
    ("shell-exec", re.compile(r"\b(os\.system|os\.popen|subprocess\.(run|call|Popen))\b")),
    ("shell-true", re.compile(r"\bshell\s*=\s*True\b")),
    ("unsafe-deserialize", re.compile(r"\b(pickle|marshal)\.(loads?|Unpickler)\b")),
    ("yaml-unsafe-load", re.compile(r"\byaml\.load\s*\((?![^)]*SafeLoader)")),
    ("csrf-exempt", re.compile(r"\bcsrf_exempt\b")),
    ("mark-safe", re.compile(r"\bmark_safe\s*\(")),
    ("weak-hash", re.compile(r"(?i)\b(md5|sha1)\s*\([^)]*(password|passwd|pwd)")),
]

SCANNER_VERSION = "materials-scanner/1.0"


def scan_file(rel: str, text: str) -> list[dict]:
    hits = []
    for ln, line in enumerate(text.splitlines(), 1):
        for name, pat in PATTERNS:
            if pat.search(line):
                hits.append({"file": rel, "line": ln, "pattern": name,
                             "quote": line.strip()[:300]})
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="法院 materials 证据包：全覆盖扫描")
    ap.add_argument("case_dir", help="案卷目录（含 index.json）")
    ap.add_argument("--source", help="原仓根（缺省取 index.json 的 source）")
    ap.add_argument("--out", help="materials 输出目录（缺省 <案卷>/materials）")
    args = ap.parse_args(argv)

    case = Path(args.case_dir).resolve()
    idx_p = case / "index.json"
    if not idx_p.is_file():
        print(f"✗ 案卷缺 index.json: {case}", file=sys.stderr)
        return 2
    index = json.loads(idx_p.read_text(encoding="utf-8"))
    universe = [f["file"] for f in index.get("files", [])]
    if not universe:
        print("✗ index.json 文件全集为空，无可扫", file=sys.stderr)
        return 2
    root = Path(args.source).resolve() if args.source else Path(index.get("source", ""))
    out = Path(args.out).resolve() if args.out else case / "materials"
    out.mkdir(parents=True, exist_ok=True)

    all_hits: list[dict] = []
    covered, missing = [], []
    for rel in universe:
        p = root / rel
        if not p.is_file():
            missing.append(rel)
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            missing.append(rel)
            continue
        covered.append(rel)
        all_hits.extend(scan_file(rel, text))

    ev_p = out / "scanner-evidence.jsonl"
    ev_p.write_text("".join(json.dumps(h, ensure_ascii=False) + "\n" for h in all_hits),
                    encoding="utf-8")
    coverage = {
        "scanner": SCANNER_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_root": str(root),
        "universe": len(universe),
        "covered": len(covered),
        "missing": missing,
        "hits": len(all_hits),
        "hits_by_pattern": {},
        "hits_by_file": {},
    }
    for h in all_hits:
        coverage["hits_by_pattern"][h["pattern"]] = \
            coverage["hits_by_pattern"].get(h["pattern"], 0) + 1
        coverage["hits_by_file"][h["file"]] = \
            coverage["hits_by_file"].get(h["file"], 0) + 1
    (out / "coverage.json").write_text(
        json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "README.md").write_text(
        "# materials 证据包\n\n"
        f"由 {SCANNER_VERSION} 于 {coverage['generated_at']} 生成。\n\n"
        f"- 文件全集（index.json）：{len(universe)} 个；实扫 {len(covered)} 个；"
        f"缺失 {len(missing)} 个。\n"
        f"- 确定性扫描命中 {len(all_hits)} 条，见 scanner-evidence.jsonl"
        "（文件/行号/模式/原文行）。\n"
        "- 口径：命中是事实，未命中不代表没问题；本包供质证时仲裁席核对"
        "跨块事实，不替代席位审查。\n",
        encoding="utf-8")
    print(f"覆盖 {len(covered)}/{len(universe)}，命中 {len(all_hits)} 条 → {out}")
    if missing:
        print(f"✗ 缺失 {len(missing)} 个文件: {missing[:5]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
