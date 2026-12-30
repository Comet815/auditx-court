#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verdict.py — 把 findings 渲染成判决书（Markdown）。

判决书是产品：按严重度排，每条带位置、证据、建议，末尾给可复核命令。
只用标准库，不依赖 auditx-core——法庭要能独立跑。
"""
from __future__ import annotations

import json
from pathlib import Path

SEV_ORDER = {"BLOCKER": 0, "MAJOR": 1, "MINOR": 2, "INFO": 3}
SEV_CN = {"BLOCKER": "阻断", "MAJOR": "严重", "MINOR": "一般", "INFO": "提示"}


def load_findings(case_dir: Path) -> list[dict]:
    """有质证结果就用质证的（只留维持的），没有就用原始指控。"""
    p = case_dir / "adjudicated.jsonl"
    if p.exists():
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("ruling") == "sustain":
                rec["severity"] = rec.get("final_severity") or rec.get("severity")
                out.append(rec)
        return out
    p = case_dir / "findings.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def adjudication_stats(case_dir: Path) -> dict | None:
    p = case_dir / "adjudicated.jsonl"
    if not p.exists():
        return None
    st = {"sustain": 0, "overrule": 0, "merge": 0}
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        st[rec.get("ruling", "sustain")] = st.get(rec.get("ruling", "sustain"), 0) + 1
    return st


def render(case_dir: Path) -> str:
    index = json.loads((case_dir / "index.json").read_text(encoding="utf-8"))
    findings = load_findings(case_dir)
    findings.sort(key=lambda f: (SEV_ORDER.get(f.get("severity"), 9),
                                 f.get("file", ""), f.get("line") or 0))

    sev = {k: 0 for k in SEV_ORDER}
    for f in findings:
        sev[f.get("severity")] = sev.get(f.get("severity"), 0) + 1
    seats = sorted({f.get("seat", "?") for f in findings})
    totals = index.get("totals", {})

    L = [f"# 审查裁决书 · {Path(index.get('source', '?')).name}\n"]
    L.append(f"> 被审仓库：`{index.get('source')}` · "
             f"{totals.get('files', 0)} 文件 / {totals.get('blocks', 0)} 块 · "
             f"席位：{'、'.join(seats) or '无'}\n")
    L.append("## 一、结论\n")
    L.append(f"- 维持指控 **{len(findings)}** 条"
             f"（阻断 {sev.get('BLOCKER', 0)} · 严重 {sev.get('MAJOR', 0)} · "
             f"一般 {sev.get('MINOR', 0)} · 提示 {sev.get('INFO', 0)}）")
    st = adjudication_stats(case_dir)
    if st:
        L.append(f"- 质证：{st.get('sustain',0)+st.get('overrule',0)+st.get('merge',0)} 条指控 → 维持 {st.get('sustain',0)} · 驳回 {st.get('overrule',0)} · 合并 {st.get('merge',0)}")
    if totals.get("unparsed"):
        L.append(f"- {totals['unparsed']} 个文件无法解析，已整文件成块（判决基础较弱，需人工看一眼）")
    if totals.get("skipped"):
        L.append(f"- {totals['skipped']} 个文件没有可审内容（只有 package 等），未开庭")
    L.append("")

    L.append("## 二、缺陷清单\n")
    L.append("| 严重度 | 席位 | 位置 | 指控 |\n|---|---|---|---|")
    for f in findings:
        loc = f"{f.get('file', '?')}:{f.get('lines') or f.get('line') or '?'}"
        L.append(f"| {SEV_CN.get(f.get('severity'), f.get('severity'))} "
                 f"| {f.get('seat', '?')} | `{loc}` | {f.get('claim', '')} |")
    L.append("")

    L.append("## 三、证据与建议\n")
    for i, f in enumerate(findings, 1):
        loc = f"{f.get('file', '?')}:{f.get('lines') or f.get('line') or '?'}"
        L.append(f"### {i}. [{SEV_CN.get(f.get('severity'), f.get('severity'))}] "
                 f"{f.get('claim', '')}\n")
        L.append(f"- **位置**：`{loc}`　**席位**：{f.get('seat')}（{f.get('model', '-')}）")
        if f.get("evidence"):
            L.append(f"- **证据**：\n\n```\n{str(f['evidence']).rstrip()}\n```")
        if f.get("suggestion"):
            L.append(f"- **建议**：{f['suggestion']}")
        fed = f.get("evidence_fed")
        if fed:
            L.append(f"- *本席收到确定性扫描证据 {fed} 条*")
        L.append("")

    L.append("## 四、可复核\n")
    L.append("```pwsh")
    L.append(f"python court.py <同一仓库> --out <案目录> --seats seats.json")
    L.append("```")
    L.append("\n块级产物在 `chunks/`，每次模型调用的元信息在 `seat_log.jsonl`；"
             "换模型或换技能要重跑。\n")
    return "\n".join(L)


def main(argv: list[str]) -> int:
    case_dir = Path(argv[1] if len(argv) > 1 else ".")
    out = Path(argv[3]) if len(argv) > 3 and argv[2] == "-o" else case_dir / "verdict.md"
    md = render(case_dir)
    out.write_text(md, encoding="utf-8")
    print(f"已生成：{out}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))


