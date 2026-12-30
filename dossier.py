#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dossier.py — 把一份或多份已终审的案卷合成案卷化判决书（Markdown）。

verdict.py 是单案、按严重度平铺；案卷化按「模块（文件所在目录）→ 文件 → 行号」
归档，给出总索引与条目号，供人从头读到尾。

用法：
    python dossier.py <案卷目录|adjudicated.jsonl> [...] [-o 案卷.md]

口径与 verdict.py 一致：有 adjudicated.jsonl 的案卷只收 ruling=="sustain"，
严重度取 final_severity。多卷只并排合卷，不重裁、不改写各卷历史账。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

SEV_ORDER = {"BLOCKER": 0, "MAJOR": 1, "MINOR": 2, "INFO": 3}
SEV_CN = {"BLOCKER": "阻断", "MAJOR": "严重", "MINOR": "一般", "INFO": "提示"}


def _posix(p) -> str:
    return str(p or "?").replace("\\", "/")


def _line_start(f: dict) -> int:
    v = f.get("lines") or f.get("line")
    m = re.match(r"\s*(\d+)", str(v)) if v is not None else None
    return int(m.group(1)) if m else 10 ** 9


def _loc(f: dict) -> str:
    return f"{_posix(f.get('file'))}:{f.get('lines') or f.get('line') or '?'}"


def _fence(text: str) -> str:
    """围栏比正文里最长的一串反引号多一个，正文带 ``` 也不会截断。"""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _read_jsonl(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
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


def load_volume(path: Path) -> dict:
    """读一卷：案卷目录（有 index.json / adjudicated.jsonl）或单个终审结果 jsonl。"""
    index: dict = {}
    if path.is_dir():
        if (path / "index.json").exists():
            try:
                index = json.loads((path / "index.json").read_text(encoding="utf-8"))
            except ValueError:
                index = {}
        adj = path / "adjudicated.jsonl"
        if adj.exists():
            recs, adjudicated = _read_jsonl(adj), True
        else:
            fp = path / "findings.jsonl"
            recs, adjudicated = (_read_jsonl(fp) if fp.exists() else []), False
    elif path.is_file():
        recs = _read_jsonl(path)
        adjudicated = any("ruling" in r for r in recs)
    else:
        raise FileNotFoundError(str(path))

    stats = {"sustain": 0, "overrule": 0, "merge": 0} if adjudicated else None
    findings = []
    for r in recs:
        if adjudicated:
            ruling = r.get("ruling", "sustain")
            stats[ruling] = stats.get(ruling, 0) + 1
            if r.get("ruling") != "sustain":
                continue
            r = dict(r)
            r["severity"] = r.get("final_severity") or r.get("severity")
        findings.append(r)
    return {"name": path.name, "kind": "dir" if path.is_dir() else "jsonl",
            "index": index, "raw": len(recs), "stats": stats,
            "findings": findings, "adjudicated": adjudicated}


def _group(volumes: list[dict]):
    """模块 → 文件 → 条目；返回按阅读顺序排好的模块列表，条目号从 1 连编。"""
    groups: dict[str, dict[str, list[dict]]] = {}
    for v in volumes:
        for f in v["findings"]:
            file = _posix(f.get("file"))
            mod = file.rsplit("/", 1)[0] if "/" in file else "(根目录)"
            groups.setdefault(mod, {}).setdefault(file, []).append(f)

    ordered = []
    for mod, files in groups.items():
        rows = []
        for file in sorted(files):
            fs = sorted(files[file], key=lambda f: (
                _line_start(f), SEV_ORDER.get(f.get("severity"), 9), str(f.get("seat", ""))))
            rows.append((file, fs))
        ordered.append((mod, rows))
    ordered.sort(key=lambda mr: (
        -sum(1 for _, fs in mr[1] for f in fs if f.get("severity") == "BLOCKER"),
        -sum(1 for _, fs in mr[1] for f in fs if f.get("severity") == "MAJOR"),
        -sum(len(fs) for _, fs in mr[1]),
        mr[0]))

    numbered = []
    n = 0
    for mod, rows in ordered:
        out_rows = []
        for file, fs in rows:
            nums = []
            for f in fs:
                n += 1
                nums.append((n, f))
            out_rows.append((file, nums))
        numbered.append((mod, out_rows))
    return numbered, n


def _sev(fs) -> Counter:
    return Counter(f.get("severity", "?") for f in fs)


def _sev_text(c: Counter, keys=("BLOCKER", "MAJOR", "MINOR", "INFO")) -> str:
    return " · ".join(f"{SEV_CN[k]} {c.get(k, 0)}" for k in keys)


def render(volumes: list[dict]) -> str:
    modules, total = _group(volumes)
    allc = Counter()
    for _, rows in modules:
        for _, nums in rows:
            allc.update(_sev(f for _, f in nums))
    nfiles = sum(len(rows) for _, rows in modules)
    srcs = sorted({_posix(v["index"].get("source")) for v in volumes if v["index"].get("source")})
    repo = Path(srcs[0]).name if srcs else "(未记录仓库)"
    any_adj = any(v["adjudicated"] for v in volumes)

    L = [f"# 审查案卷 · {repo}\n"]
    if srcs:
        L.append(f"> 被审仓库：`{srcs[0]}`\n")
    unit = "维持指控" if any_adj else "指控"
    L.append(f"> 合卷：**{total} 条{unit}**（{_sev_text(allc)}）· {nfiles} 个文件 · {len(modules)} 个模块\n")
    if any_adj:
        L.append("> 口径：只收质证「维持」项，严重度取终审值；每卷各自终审，合卷只并排归档，"
                 "不合并、不重裁，不回改各卷历史账。\n")
    else:
        L.append("> 口径：未经质证（无 adjudicated.jsonl），收原始指控。\n")

    # 一、合卷来源
    L.append("## 一、合卷来源\n")
    L.append("| 卷 | 输入 | 切分（index） | 原始指控 | 质证：维持 / 驳回 / 合并 | 本卷维持 | 阻断 | 严重 | 一般 | 提示 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    raw_sum, st_sum, sus_sum = 0, Counter(), 0
    for v in volumes:
        t = v["index"].get("totals", {})
        cover = f"{t.get('files', '?')} 文件 / {t.get('blocks', '?')} 块" if t else "—"
        c = _sev(v["findings"])
        st = v["stats"]
        ruling = (f"{st.get('sustain', 0)} / {st.get('overrule', 0)} / {st.get('merge', 0)}"
                  if st else "未经质证")
        L.append(f"| {v['name']} | {'案卷目录' if v['kind'] == 'dir' else '终审结果 jsonl'} "
                 f"| {cover} | {v['raw']} | {ruling} | {len(v['findings'])} "
                 f"| {c.get('BLOCKER', 0)} | {c.get('MAJOR', 0)} | {c.get('MINOR', 0)} | {c.get('INFO', 0)} |")
        raw_sum += v["raw"]
        sus_sum += len(v["findings"])
        if st:
            st_sum.update({k: st.get(k, 0) for k in ("sustain", "overrule", "merge")})
    ruling_sum = (f"{st_sum.get('sustain', 0)} / {st_sum.get('overrule', 0)} / {st_sum.get('merge', 0)}"
                  if any_adj else "未经质证")
    L.append(f"| **合计** | | | {raw_sum} | {ruling_sum} | **{sus_sum}** "
             f"| **{allc.get('BLOCKER', 0)}** | **{allc.get('MAJOR', 0)}** | **{allc.get('MINOR', 0)}** | **{allc.get('INFO', 0)}** |")
    L.append("")

    # 二、总索引
    L.append("## 二、总索引\n")
    L.append("正文顺序：模块按「阻断数 → 严重数 → 条数」从重到轻；模块内文件按路径；"
             "同一文件内按源码行号从上到下。条目号 `#001` 起连编，可按号引用。\n")
    L.append("| 模块 | 文件 | 条目号 | 条数 | 阻断 | 严重 | 一般 | 提示 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for mod, rows in modules:
        for file, nums in rows:
            c = _sev(f for _, f in nums)
            lo, hi = nums[0][0], nums[-1][0]
            rng = f"#{lo:03d}" if lo == hi else f"#{lo:03d}–#{hi:03d}"
            L.append(f"| `{mod}` | `{file}` | {rng} | {len(nums)} | {c.get('BLOCKER', 0)} "
                     f"| {c.get('MAJOR', 0)} | {c.get('MINOR', 0)} | {c.get('INFO', 0)} |")
    L.append(f"| **合计** | **{nfiles} 个文件** | **#001–#{total:03d}** | **{total}** | **{allc.get('BLOCKER', 0)}** "
             f"| **{allc.get('MAJOR', 0)}** | **{allc.get('MINOR', 0)}** | **{allc.get('INFO', 0)}** |")
    L.append("")

    # 三、案卷正文
    L.append("## 三、案卷正文\n")
    for mod, rows in modules:
        mc = _sev(x for _, nums in rows for _, x in nums)
        L.append(f"### 模块 `{mod}`（{sum(len(nums) for _, nums in rows)} 条：{_sev_text(mc)}）\n")
        for file, nums in rows:
            fc = _sev(f for _, f in nums)
            lo, hi = nums[0][0], nums[-1][0]
            rng = f"#{lo:03d}" if lo == hi else f"#{lo:03d}–#{hi:03d}"
            L.append(f"#### 文件 `{file}`（{rng} · {len(nums)} 条：{_sev_text(fc)}）\n")
            for n, f in nums:
                sev = f.get("severity")
                L.append(f"##### #{n:03d} · {SEV_CN.get(sev, sev)} · {f.get('seat', '?')} · `{f.get('lines') or f.get('line') or '?'}`\n")
                L.append(f"**{f.get('claim', '')}**\n")
                meta = f"- **位置**：`{_loc(f)}`　**席位**：{f.get('seat', '?')}（{f.get('model', '-')}）"
                if f.get("category"):
                    meta += f"　**类别**：{f['category']}"
                L.append(meta)
                ev = str(f.get("evidence") or "").rstrip()
                if ev:
                    fence = _fence(ev)
                    L.append(f"- **证据**：\n\n{fence}\n{ev}\n{fence}")
                if f.get("evidence_fed"):
                    L.append(f"- *本席收到确定性扫描证据 {f['evidence_fed']} 条*")
                if f.get("suggestion"):
                    L.append(f"- **建议**：{f['suggestion']}")
                if f.get("reason"):
                    L.append(f"- **质证**：维持 — {str(f['reason']).strip()}")
                L.append("")

    # 四、复核
    L.append("## 四、复核\n")
    L.append("- 本卷由 `dossier.py` 从下列终审结果生成，只读其中维持项：")
    for v in volumes:
        extra = ""
        t = v["index"].get("totals", {})
        if t:
            extra = f"（index：{t.get('files', '?')} 文件 / {t.get('blocks', '?')} 块）"
        L.append(f"  - {v['name']}{extra}")
    L.append("- 条数核对：合卷维持 "
             + " + ".join(str(len(v["findings"])) for v in volumes)
             + f" = **{total}**")
    L.append("- 重新生成：\n")
    L.append("```pwsh")
    L.append("python dossier.py <案卷目录|adjudicated.jsonl> [...] -o 案卷.md")
    L.append("```")
    L.append("")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="案卷化：多卷终审结果 → 按模块/文件/行号归档的判决书")
    ap.add_argument("inputs", nargs="+", help="案卷目录（含 index.json/adjudicated.jsonl）或终审结果 jsonl")
    ap.add_argument("-o", "--out", help="输出 Markdown（默认打印到标准输出）")
    args = ap.parse_args(argv)
    try:
        volumes = [load_volume(Path(p)) for p in args.inputs]
    except FileNotFoundError as exc:
        print(f"找不到输入：{exc}", file=sys.stderr)
        return 2
    md = render(volumes)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        total = sum(len(v["findings"]) for v in volumes)
        print(f"已生成：{out}（{total} 条维持 · {md.count(chr(10)) + 1} 行）")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
