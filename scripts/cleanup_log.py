"""按 comparison.json 生成或校验实测记录，比较正式件的清理、用料与打印耗时。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import re

KINDS = {"main": "正式件", "fit": "通用试件", "local_fit": "同向短样"}
PAIRS = (("B", "D"), ("A", "C"), ("A", "E"))
HEADERS = {
    "design": "方案", "kind": "盘类", "plate_no": "盘号", "plate": "3MF相对路径", "sha256": "文件SHA256",
    "cleanup_minutes": "实测清理分钟（去支撑和边裙）", "grams": "实测总耗材克（含支撑）",
    "print_minutes": "实测打印分钟", "difficulty": "清理难度（1易至5难）",
    "adhesion": "附着（良好/翘边/脱落）", "fit": "试配（通过/偏松/偏紧/失败/不适用）",
    "batch": "批次或日期", "notes": "备注（材料、层高、异常部位等）",
}
METRICS = ("cleanup_minutes", "grams", "print_minutes")
CHOICES = {"difficulty": ("1", "2", "3", "4", "5"), "adhesion": ("良好", "翘边", "脱落"),
           "fit": ("通过", "偏松", "偏紧", "失败", "不适用")}


def _check(valid, message):
    if not valid:
        raise ValueError(message)


def _plates(root, comparison):
    """Check source files independently of the CSV and prepare immutable columns."""
    result = {}
    for design, entries in comparison["plates"].items():
        _check(design.isascii() and design.isalnum(), f"方案编号有误 {design}")
        for i, record in enumerate(entries, start=1):
            rel = record["plate"]
            path = root/rel
            _check(rel not in result and not Path(rel).is_absolute() and ".." not in Path(rel).parts
                   and path.suffix.lower() == ".3mf" and path.is_file()
                   and path.resolve().is_relative_to(root.resolve()), f"盘文件缺失、重复或路径有误 {rel}")
            with path.open("rb") as fp:
                digest = hashlib.file_digest(fp, "sha256").hexdigest()
            _check(digest == record["sha256"], f"盘文件与 comparison.json 的 SHA256 不符 {rel}")
            match = re.fullmatch(r"plate_(\d+)", path.stem)
            number = int(match[1]) if match else i
            result[rel] = dict(design=design, kind=KINDS[record["kind"]], plate_no=str(number),
                               plate=rel, sha256=digest)
    _check(result, "comparison.json 中没有可记录的盘")
    return result


def _read(path, expected):
    records = {}
    with path.open(newline="", encoding="utf-8-sig") as fp:
        reader = csv.DictReader(fp, strict=True)
        _check(reader.fieldnames == list(HEADERS.values()), "表头不匹配，请使用当前版本的 CSV 模板")
        for row in reader:
            where = f"{path.name} 第 {reader.line_num} 行"
            _check(None not in row and None not in row.values(), f"{where} 列数有误")
            data = {k: row[v].strip() for k, v in HEADERS.items()}
            rel = data["plate"]
            _check(rel in expected and rel not in records, f"{where} 路径未知或重复 {rel}")
            for key, value in expected[rel].items():
                _check(data[key] == value, f"{where} {HEADERS[key]} 与原盘不符")
            missing = []
            for key in (*METRICS, *CHOICES):
                raw = data[key]
                if not raw:
                    missing.append(HEADERS[key])
                    data[key] = None
                    continue
                msg = f"{where} {HEADERS[key]} 填写有误"
                if key in METRICS:
                    try:
                        value = float(raw)
                    except ValueError as exc:
                        raise ValueError(msg) from exc
                    _check(math.isfinite(value) and (value >= 0 if key == "cleanup_minutes" else value > 0), msg)
                    data[key] = value
                else:
                    _check(raw in CHOICES[key], msg)
                    if key == "difficulty":
                        data[key] = int(raw)
            issue = data["adhesion"] in ("翘边", "脱落") or data["fit"] in ("偏松", "偏紧", "失败")
            data.update(missing=missing, issue=issue, status="pending" if missing else "review" if issue else "recorded")
            records[rel] = data
    missing_plates = set(expected) - set(records)
    _check(not missing_plates, "实测表缺少盘 " + "、".join(sorted(missing_plates)))
    return records


def write_log(root: Path, comparison: dict, *, csv_path: Path | None = None) -> Path:
    """Create a UTF-8 BOM spreadsheet template. Existing records are validated read-only."""
    root = Path(root)
    path = Path(csv_path) if csv_path is not None else root/"cleanup.csv"
    expected = _plates(root, comparison)
    if path.exists():
        _read(path, expected)
        return path
    with path.open("x", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp)
        writer.writerow(HEADERS.values())
        for row in expected.values():
            writer.writerow([row.get(k, "") for k in HEADERS])
    return path


def _totals(rows):
    # Each metric needs every main plate. A missing measurement never counts as zero.
    totals = {}
    for key in METRICS:
        values = [row[key] for row in rows]
        totals[key] = round(math.fsum(values), 6) if values and None not in values else None
    issues = [row["plate"] for row in rows if row["issue"]]
    pending = [row["plate"] for row in rows if row["missing"]]
    status = "pending" if pending or not rows else "review" if issues else "recorded"
    return dict(status=status, plate_count=len(rows), issues=issues, pending=pending, **totals)


def summarize(root: Path, comparison: dict, *, csv_path: Path | None = None) -> dict:
    root = Path(root)
    path = Path(csv_path) if csv_path is not None else root/"cleanup.csv"
    records = _read(path, _plates(root, comparison))
    # The master's two 3MFs are alternative builds. Never total them as one job.
    totals = {key: _totals([r for r in records.values()
                           if r["design"] == key and r["kind"] == KINDS["main"]])
              for key in comparison["plates"] if key != "master"}
    pairs = {}
    for left, right in PAIRS:
        a, b = (totals.get(k, _totals([])) for k in (left, right))
        state = {a["status"], b["status"]}
        delta = {key: None if a[key] is None or b[key] is None else round(a[key]-b[key], 6)
                 for key in METRICS}
        pairs[f"{left}-{right}"] = dict(
            status="pending" if "pending" in state else "review" if "review" in state else "recorded",
            delta=delta, issues=a["issues"]+b["issues"])
    return dict(source_sha256=comparison.get("source_sha256"), records=records, main=totals, pairs=pairs,
                note="仅对比正式件，前者减后者。缺测留空，估算值不补入。异常记录需复核，不能据此判定量产或持姿通过。")


def _display(summary):
    print(summary["note"])
    print("pending 表示待测，review 表示有异常，recorded 表示已记录。")
    completed = sum(not x["missing"] for x in summary["records"].values())
    print(f"已完整记录 {completed}/{len(summary['records'])} 盘，含试件及母版。")
    for pair, item in summary["pairs"].items():
        def delta(k):
            value = item["delta"][k]
            return "pending" if value is None else f"{value:+.3f}"
        print(f"{pair}  {item['status']}  清理分钟 {delta('cleanup_minutes')}  "
              f"耗材克 {delta('grams')}  打印分钟 {delta('print_minutes')}")
        if item["issues"]:
            print("  请复核 " + "、".join(item["issues"]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, help="含 comparison.json 的交付目录")
    cli.add_argument("--init", action="store_true", help="首次建立空表，已有表只校验")
    cli.add_argument("--csv", type=Path, help="实填副本路径，建议放在交付目录外")
    cli.add_argument("-o", "--out", type=Path, help="另存为新的 JSON 汇总文件")
    args = cli.parse_args()
    try:
        comparison = json.loads((args.root/"comparison.json").read_text(encoding="utf-8"))
        if args.init:
            write_log(args.root, comparison, csv_path=args.csv)
        report = summarize(args.root, comparison, csv_path=args.csv)
        if args.out:
            with args.out.open("x", encoding="utf-8") as fp:
                json.dump(report, fp, indent=2, ensure_ascii=False, allow_nan=False)
                fp.write("\n")
        _display(report)
    except (ValueError, KeyError, OSError, csv.Error) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
