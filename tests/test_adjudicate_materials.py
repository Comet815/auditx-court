#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""adjudicate.py 的 materials 接线回归：materials/scanner-evidence.jsonl 按文件进仲裁输入。

钉三件事：该文件的扫描命中按文件精确追加到仲裁 user 提示；别的文件不串味；
没有证据包时行为与旧版一致（不追加、不报错）。用桩仲裁席，不碰网络。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import adjudicate  # noqa: E402
import seats as seats_mod  # noqa: E402


def _mkcase(td: Path, with_materials: bool) -> Path:
    case = td / ("case-mat" if with_materials else "case-plain")
    (case / "chunks" / "pkg_app").mkdir(parents=True)
    (case / "chunks" / "pkg_app" / "chunk_01_w.py").write_text(
        "cur.execute('SELECT * FROM t WHERE id=' + uid)\n", encoding="utf-8")
    (case / "index.json").write_text(json.dumps({
        "source": "/repo/demo", "totals": {"files": 1, "blocks": 1},
        "files": [{"file": "pkg/app.py", "chunk_dir": "chunks/pkg_app"}]}), encoding="utf-8")
    recs = [
        {"seat": "security", "severity": "MAJOR", "file": "pkg/app.py", "line": 1,
         "lines": "1-1", "claim": "SQL 拼接", "block": "chunk_01_w.py", "evidence": "x"},
        {"seat": "robustness", "severity": "MINOR", "file": "pkg/app.py", "line": 1,
         "lines": "1-1", "claim": "占位指控", "block": "chunk_01_w.py", "evidence": "y"},
    ]
    (case / "findings.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n", encoding="utf-8")
    if with_materials:
        (case / "materials").mkdir()
        hit = {"file": "pkg/app.py", "line": 1, "pattern": "sql-concat",
               "quote": "cur.execute('SELECT * FROM t WHERE id=' + uid)"}
        other = {"file": "pkg/other.py", "line": 9, "pattern": "debug-true", "quote": "DEBUG = True"}
        (case / "materials" / "scanner-evidence.jsonl").write_text(
            json.dumps(hit, ensure_ascii=False) + "\n" + json.dumps(other) + "\n", encoding="utf-8")
    return case


def main() -> int:
    ok = True
    seen: list[tuple[str, str]] = []

    def fake_call(seat, system, user, timeout=300):
        seen.append((system, user))
        return {"text": json.dumps({"id": 1, "ruling": "sustain", "severity": "MAJOR",
                                    "reason": "有"}, ensure_ascii=False) + "\n" +
                        json.dumps({"id": 2, "ruling": "overrule", "reason": "空"}),
                "usage": {}, "ms": 0, "cached": False}

    seats = [{"name": "security", "model": "m", "base_url": "http://x", "key_env": "X"}]
    orig = seats_mod.call_cached
    seats_mod.call_cached = fake_call
    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            st = adjudicate.run(_mkcase(td, True), seats, arbiter_name="security")
            system, user = seen[-1]
            cond = ("扫描证据（确定性扫描，非席位意见）" in user
                    and "L1 [sql-concat]" in user
                    and "DEBUG = True" not in user          # 别的文件不串味
                    and "扫描未命中不等于问题不存在" in system
                    and "不许仅凭未命中驳回" in system)
            print(f"  {'OK' if cond else 'FAIL'} 有证据包：按文件追加扫描证据 + 判据进仲裁技能")
            ok &= cond
            cond = st["groups"] == 1 and st["sustained"] == 1 and st["overruled"] == 1
            print(f"  {'OK' if cond else 'FAIL'} 裁定照常落盘（维持 1 / 驳回 1）")
            ok &= cond
            adj = [json.loads(l) for l in (td / "case-mat" / "adjudicated.jsonl").read_text(
                encoding="utf-8").splitlines() if l.strip()]
            ok &= {a["_id"]: a["ruling"] for a in adj} == {1: "sustain", 2: "overrule"}
            adj_p = td / "case-mat" / "adjudicated.jsonl"
            print(f"  {'OK' if adj_p.exists() else 'FAIL'} adjudicated.jsonl 带 _id/ruling")

            seen.clear()
            adjudicate.run(_mkcase(td, False), seats, arbiter_name="security")
            system, user = seen[-1]
            cond2 = "扫描证据（确定性扫描，非席位意见）" not in user
            print(f"  {'OK' if cond2 else 'FAIL'} 无证据包：不追加、不报错（行为同旧版）")
            ok &= cond2
    finally:
        seats_mod.call_cached = orig
    print("全过" if ok else "有失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
