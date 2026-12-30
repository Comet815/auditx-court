#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""court.py — 审查庭入口：仓库进，切块、三席开庭、质证、判决书出。

用法：
    python court.py <仓库路径> --out <案卷目录> [--seats seats.json] [选项见 --help]

产物（--out 会被清空重建，仅保留已有 materials/）：
    index.json          汇总（每文件块数 / 失败 / 未解析 / 跳过 / chunker 异常）
    chunks/<slug>/      该文件的块与 manifest（来自 auditx-ocr-bridge）
    findings.jsonl      三席原始指控（给了 --seats 才有）
    seat_log.jsonl      每次席位调用的元信息（给了 --seats 才有）
    coverage.jsonl      各席覆盖声明（可为空）
    adjudicated.jsonl   质证裁定：sustain / overrule / merge（给了 --seats 才有）
    verdict.md          判决书（只收维持项）

依赖：Python 标准库；切块用 auditx-ocr-bridge（默认同级目录 ../auditx-ocr-bridge，
或用环境变量 AUDITX_BRIDGE 指定）。--seats 配置里的 key 从环境变量读取。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

# 扩展名 → bridge 的 chunker。加语言只改这里，不写第二套切分。
CHUNKERS = {
    ".py": "chunk_big.py",
    ".js": "chunk_js.py",
    ".mjs": "chunk_js.py",
    ".cjs": "chunk_js.py",
    ".ts": "chunk_ts.py",
    ".tsx": "chunk_ts.py",
    ".vue": "chunk_vue.py",
    ".go": "chunk_go.py",
    ".rs": "chunk_rust.py",
    ".java": "chunk_java.py",
}

SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build"}


def bridge_dir() -> Path:
    env = os.environ.get("AUDITX_BRIDGE")
    if env:
        return Path(env).expanduser().resolve()
    return (Path(__file__).resolve().parent.parent / "auditx-ocr-bridge").resolve()


def iter_sources(root: Path, only: list[str] | None = None):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            p = Path(dirpath) / name
            if p.suffix.lower() not in CHUNKERS:
                continue
            rel = p.relative_to(root).as_posix()
            if only and not any(s in rel for s in only):
                continue
            yield p


def slug_for(rel: Path) -> str:
    """文件相对路径 → 案目录里稳定的名字（避免路径分隔符与奇怪字符）。"""
    return "_".join(rel.with_suffix("").parts).replace(" ", "-") or "root"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="审查庭：仓库进，切块出")
    ap.add_argument("source", help="要审的仓库/目录")
    ap.add_argument("--out", required=True, help="案目录（会被清空）")
    ap.add_argument("--max-lines", type=int, default=160,
                    help="每块最多行数（透传给 chunker）")
    ap.add_argument("--seats", help="席位配置 JSON；给了就开庭，不给只切块")
    ap.add_argument("--skills-dir", help="席位技能目录（<seat>.md），可选")
    ap.add_argument("--limit", type=int, help="最多调用多少次模型（冒烟用）")
    ap.add_argument("--only", help="只切这些路径（逗号分隔的子串，成本控制用）")
    ap.add_argument("--workers", type=int, default=6, help="并发席位调用数")
    ap.add_argument("--no-adjudicate", action="store_true", help="跳过质证轮")
    args = ap.parse_args(argv)

    src = Path(args.source).resolve()
    if not src.exists():
        print(f"源路径不存在: {src}", file=sys.stderr)
        return 2
    bridge = bridge_dir()
    if not (bridge / "chunk_js.py").exists():
        print(f"找不到 bridge：{bridge}（用 AUDITX_BRIDGE 指定）", file=sys.stderr)
        return 2

    out = Path(args.out).resolve()
    # 重跑案目录时保留 materials/：那是外部放进来的证据包（扫描证据等），
    # 不该被一次切分重跑清掉（否则证据静默消失，判决里还看不出来）。
    keep = out / "materials"
    stash = None
    if keep.exists():
        stash = out.parent / (out.name + ".materials.bak")
        if stash.exists():
            import shutil
            shutil.rmtree(stash)
        keep.rename(stash)
    if out.exists():
        import shutil
        shutil.rmtree(out)
    (out / "chunks").mkdir(parents=True)
    if stash is not None:
        stash.rename(out / "materials")

    results = []
    totals = {"files": 0, "blocks": 0, "failed": 0,
              "unparsed": 0, "skipped": 0, "chunker_error": 0}
    only = [s.strip() for s in args.only.split(",")] if args.only else None
    for f in sorted(iter_sources(src, only)):
        rel = f.relative_to(src)
        chunker = CHUNKERS[f.suffix.lower()]
        chunk_out = out / "chunks" / slug_for(rel)
        r = subprocess.run(
            [sys.executable, str(bridge / chunker), str(f),
             "--out", str(chunk_out), "--no-git",
             "--max-lines", str(args.max_lines)],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        man_p = chunk_out / "manifest.json"
        man = None
        if man_p.exists():
            try:
                man = json.loads(man_p.read_text(encoding="utf-8"))
            except ValueError:
                man = None
        row = {
            "file": rel.as_posix(),
            "chunker": chunker,
            "rc": r.returncode,
            "blocks": len(man["chunks"]) if man else 0,
            "failed": (man or {}).get("failed", 0),
            "unparsed": (man or {}).get("unparsed"),
            "skipped": (man or {}).get("skipped"),
            "chunk_dir": chunk_out.relative_to(out).as_posix(),
            "stderr": r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "",
        }
        results.append(row)
        totals["files"] += 1
        totals["blocks"] += row["blocks"]
        totals["failed"] += row["failed"]
        totals["unparsed"] += 1 if row["unparsed"] else 0
        totals["skipped"] += 1 if row["skipped"] else 0
        # rc=2 是 chunker 明确拒收（不可读/语法坏），不是静默；记下来但不炸掉整案
        if r.returncode not in (0, 1, 2):
            totals["chunker_error"] += 1
            print(f"! {rel}: chunker rc={r.returncode} {row['stderr']}", file=sys.stderr)

    (out / "index.json").write_text(
        json.dumps({"source": src.as_posix(), "totals": totals, "files": results},
                   ensure_ascii=False, indent=2),
        encoding="utf-8")

    print(f"切完：{totals['files']} 个文件 / {totals['blocks']} 块 → {out}")
    print(f"  失败块 {totals['failed']} · 未解析 {totals['unparsed']} · "
          f"跳过 {totals['skipped']} · chunker 异常 {totals['chunker_error']}")
    if totals["unparsed"]:
        print("  未解析的文件已整文件作一块，判决时会带 unparsed 标记")

    if args.seats:
        import seats as seats_mod
        cfg = Path(args.seats)
        if not cfg.exists():
            print(f"席位配置不存在: {cfg}", file=sys.stderr)
            return 2
        try:
            seat_list = seats_mod.load_seats(cfg)
        except (OSError, ValueError, KeyError) as exc:
            print(f"席位配置读不了: {exc}", file=sys.stderr)
            return 2
        skills = Path(args.skills_dir) if args.skills_dir else (Path(__file__).parent / "skills")
        res = seats_mod.run(out, seat_list, skills if skills.exists() else None, args.limit, workers=args.workers)
        print(f"开庭：{res['calls']} 次调用 / {res['findings']} 条指控 → {out / 'findings.jsonl'}")
        if not args.no_adjudicate:
            import adjudicate as adj_mod
            st = adj_mod.run(out, seat_list, arbiter_name="security")
            print(f"质证：{st['groups']} 组 · 维持 {st['sustained']} · "
                  f"驳回 {st['overruled']} · 合并 {st['merged']}")
        import verdict as verdict_mod
        md = verdict_mod.render(out)
        (out / "verdict.md").write_text(md, encoding="utf-8")
        print(f"判决书：{out / 'verdict.md'}（{md.count(chr(10)) + 1} 行）")

    return 0 if totals["chunker_error"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())




