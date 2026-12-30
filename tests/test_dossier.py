#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dossier.py 的最小回归：多卷终审 → 按模块/文件/行号归档的案卷。

钉三件事：只收维持项；同文件内按行号排（不是按严重度平铺）；多卷合卷只相加不重裁。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _case(d: Path, source, totals, recs):
    d.mkdir(parents=True, exist_ok=True)
    (d / "index.json").write_text(json.dumps(
        {"source": source, "totals": totals, "files": []}, ensure_ascii=False), encoding="utf-8")
    (d / "adjudicated.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n", encoding="utf-8")


def _f(file, lines, claim, seat="security", sev="MAJOR", **kw):
    r = {"seat": seat, "severity": sev, "file": file, "lines": lines,
         "claim": claim, "evidence": "e", "model": "m"}
    r.update(kw)
    return r


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        a = td / "case-a"
        _case(a, "/repo/demo",
              {"files": 3, "blocks": 4},
              [_f("pkg/a.py", "20-30", "A-second", ruling="sustain", final_severity="MAJOR"),
               _f("pkg/a.py", "5-6", "A-first", ruling="sustain", final_severity="BLOCKER"),
               _f("pkg/a.py", "99-99", "DROPPED", ruling="overrule"),
               _f("pkg/b.py", "1-1", "MERGED", ruling="merge"),
               _f("top.py", "1-2", "ROOT", seat="robustness", ruling="sustain",
                  final_severity="MINOR", reason="root reason")])
        b = td / "case-b"
        _case(b, "/repo/demo", {"files": 1, "blocks": 1},
              [_f("pkg/a.py", "40-41", "B-third", ruling="sustain", final_severity="MAJOR"),
               _f("pkg/sub/c.py", "3-3", "C-info", seat="simplicity", ruling="sustain",
                  final_severity="INFO")])
        out = td / "dossier.md"
        r = subprocess.run([sys.executable, str(ROOT / "dossier.py"), str(a), str(b),
                            "-o", str(out)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        ok = r.returncode == 0 and out.exists()
        md = out.read_text(encoding="utf-8") if out.exists() else ""

        def check(name, cond, detail=""):
            nonlocal ok
            print(f"  {'OK' if cond else 'FAIL'} {name}" + ("" if cond else f" — {detail}"))
            ok &= bool(cond)

        check("退出码 0 且产出 md", ok, r.stderr[-200:])
        check("合卷总数/严重度/文件/模块",
              "合卷：**5 条维持指控**（阻断 1 · 严重 2 · 一般 1 · 提示 1）· 3 个文件 · 3 个模块" in md)
        check("驳回与合并项不进正文", "DROPPED" not in md and "MERGED" not in md)
        check("驳回/合并/维持照实统计",
              "| 5 | 3 / 1 / 1 | 3 |" in md and "| 7 | 5 / 1 / 1 | **5** |" in md, md[:900])
        check("跨卷同一文件合并且按行号排",
              md.find("A-first") < md.find("A-second") < md.find("B-third")
              and "##### #001 · 阻断 · security · `5-6`" in md
              and "##### #002 · 严重 · security · `20-30`" in md
              and "##### #003 · 严重 · security · `40-41`" in md, md[:400])
        check("模块按风险排序：有阻断的 pkg 第一，根目录单列",
              md.find("### 模块 `pkg`") < md.find("### 模块 `(根目录)`") < md.find("### 模块 `pkg/sub`"))
        check("条目号连编且索引给区间",
              "#001–#003" in md and "**#001–#005**" in md and "##### #005 · 提示 · simplicity · `3-3`" in md)
        check("质证理由带进正文", "**质证**：维持 — root reason" in md)

        # 未质证的案卷（只有 findings.jsonl）：不收窄，原样归档
        c = td / "case-c"
        c.mkdir()
        (c / "findings.jsonl").write_text(json.dumps(
            _f("x.rb", "7-8", "RAW", seat="robustness", sev="MINOR"), ensure_ascii=False) + "\n",
            encoding="utf-8")
        out2 = td / "d2.md"
        r = subprocess.run([sys.executable, str(ROOT / "dossier.py"), str(c), "-o", str(out2)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        md2 = out2.read_text(encoding="utf-8") if out2.exists() else ""
        check("未经质证的案卷原样收、并标明",
              r.returncode == 0 and "未经质证" in md2 and "RAW" in md2 and "**1 条指控**" in md2,
              md2[:200] + r.stderr[-200:])

    print("全过" if ok else "有失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
