#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""score_known.py — 拿 known.md 的明牌答案给 findings 打分。

口径：
- 每条明牌答案 = (文件, 行号 或 None)。行号 None 表示「全文设计性问题」，
  只要该文件上有指控就算命中。
- 命中 = 同一文件有指控，且行号差 ≤ TOL（默认 8 行）；None 的条目只看文件。
- 一条指控可命中多条明牌（同一文件多个 sink），不去重惩罚。
- 不在明牌里的指控记为「待判」——未必是误报，但必须人工看一眼。

用法：python tools/score_known.py <known.md> <findings.jsonl> [--tol 8]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ENTRY = re.compile(r"^- `([^`]+)`.*?(?:L(\d+))?")
LINE = re.compile(r"L(\d+)")


def parse_known(path: Path) -> list[dict]:
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        m = ENTRY.match(raw.strip())
        if not m:
            continue
        f, ln = m.group(1), m.group(2)
        if ln is None:
            # 取该条里第一个 L<数字> 当主要 sink；没有就按全文算
            hits = LINE.findall(raw)
            ln = hits[0] if hits else None
        out.append({"file": f, "line": int(ln) if ln else None})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("known")
    ap.add_argument("findings")
    ap.add_argument("--tol", type=int, default=8)
    a = ap.parse_args(argv)
    known = parse_known(Path(a.known))
    finds = []
    for line in Path(a.findings).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            finds.append(rec)

    hit = []
    miss = []
    for k in known:
        cands = [f for f in finds if f.get("file") == k["file"]]
        if k["line"] is None:
            ok = bool(cands)
        else:
            ok = any(f.get("line") is not None
                     and abs(f["line"] - k["line"]) <= a.tol for f in cands)
        (hit if ok else miss).append(k)

    used = set()
    for f in finds:
        for k in known:
            if f.get("file") != k["file"]:
                continue
            if k["line"] is None or (f.get("line") is not None
                                     and abs(f["line"] - k["line"]) <= a.tol):
                used.add(id(f))
    pending = [f for f in finds if id(f) not in used]

    print(f"明牌 {len(known)} 条：命中 {len(hit)}，漏报 {len(miss)}")
    for k in miss:
        print(f"  MISS  {k['file']}  L{k['line'] if k['line'] else '*'}")
    print(f"\n指控 {len(finds)} 条：对上明牌 {len(finds) - len(pending)}，"
          f"待判 {len(pending)}")
    for f in pending:
        print(f"  ?  {f.get('file')}:{f.get('lines') or f.get('line')} "
             f"[{f.get('seat')}] {str(f.get('claim', ''))[:70]}")
    return 0 if not miss else 1


if __name__ == "__main__":
    sys.exit(main())
