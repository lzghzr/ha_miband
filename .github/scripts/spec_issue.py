"""Render the weekly spec-drift issue from the machine-readable pipeline report."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlencode


def link(urn):
    if not urn:
        return "尚无基线"
    url = "https://miot-spec.org/miot-spec-v2/instance?" + urlencode({"type": urn})
    return f"[v{urn.rsplit(':', 1)[-1]}]({url})"


def diff_lines(oid, rows):
    for row in rows:
        values = [json.dumps(row[key], ensure_ascii=False) for key in ("from", "to")]
        yield f"- `{oid}` {row['field']}：`{values[0]}` → `{values[1]}`"


def missing_enum_comment(row):
    before, after = row["from"], row["to"]
    return (row["field"].split("/")[-2:-1] == ["values"]
            and isinstance(before, list) and isinstance(after, list)
            and len(before) == len(after) == 2
            and before[0] == after[0] and bool(before[1]) and after[1] == "")


def changes_for_issue(changes):
    """Keep upstream comment omissions in the artifact, not the notification."""
    result = {}
    for model, change in changes.items():
        details = dict(change["details"])
        changed = []
        for oid in change["changed"]:
            rows = [row for row in details.pop(oid) if not missing_enum_comment(row)]
            if rows:
                details[oid] = rows
                changed.append(oid)
        if (changed or change["added"] or change["removed"]
                or change["from"] != change["to"] or change["from_source"] != change["to_source"]
                or change["unknown_objectids"] or change["incompatible_objects"]):
            result[model] = dict(change, details=details, changed=changed)
    return result


def body(changes):
    lines = ["<!-- device-check:released-specs -->",
             "以下在库型号的已发布规格与审核基线不同。完整差异、变化型号的原始规格和候选基线见本次运行的 `device-check-output`。"]
    for model, change in sorted(changes_for_issue(changes).items()):
        lines.append(f"\n### `{model}`：{link(change['from'])} → {link(change['to'])}")
        if change["from_source"] and change["from_source"] != change["to_source"]:
            lines.append("- 规格来源：原直查接口 → 已发布目录。")
        for key, label in (("added", "新增"), ("removed", "移除")):
            for oid in change[key]:
                lines.append(f"- {label} `{oid}` {change['details'][oid].split(':')[0]}")
        for oid in change["changed"]:
            lines.extend(diff_lines(oid, change["details"][oid]))
        if not (change["added"] or change["removed"] or change["changed"]):
            lines.append("- 广播属性、事件及参数未变。")
        if change["unknown_objectids"]:
            lines.append("- 解析器未识别：" + "、".join(change["unknown_objectids"]) + "；本轮不提交、不发布。")
        if conflicts := change["incompatible_objects"]:
            lines.append("- 与解析器已审核规格不兼容：" + "、".join(conflicts) + "；本轮不提交、不发布。")
            for oid in change["added"]:
                lines.extend(diff_lines(oid, conflicts.get(oid, [])))
    return "\n".join(lines)


def new_device_body(devices, log):
    lines = ["<!-- device-check:manual -->",
             "以下新设备的广播对象需要人工核验。本轮不提交、不发布。", ""]
    for device in devices:
        unknown, conflicts = device["unknown_objectids"], device["incompatible_objects"]
        if not (unknown or conflicts):
            continue
        model = device["model"]
        lines += [f"### {device.get('pd_name_zh') or model}（`{model}`）", ""]
        if unknown:
            lines.append("- 解析器未识别：" + "、".join(f"`0x{oid:04X}`" for oid in unknown))
        if conflicts:
            lines.append("- 与解析器已审核规格的差异（已审核 → 新规格）：")
            for oid, rows in conflicts.items():
                lines.extend(diff_lines(oid, rows))
        lines.append("")
    lines += ["核对规格后处理对应对象，再重跑周检。",
              "<!-- device-check:stable:end -->", "<details><summary>流水线日志</summary>", "",
              "```", log.strip(), "```", "", "</details>"]
    return "\n".join(lines)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("report", type=Path)
    cli.add_argument("--new-devices", type=Path, metavar="LOG")
    args = cli.parse_args()
    report = json.loads(args.report.read_bytes())
    full = (new_device_body(report["supported"], args.new_devices.read_text(encoding="utf-8"))
            if args.new_devices else body(report["existing_specs"]["changes"]))
    # GitHub issue bodies have a size limit; the complete report is always an artifact.
    print(full if len(full.encode()) <= 60000 else
          full.encode()[:59000].decode(errors="ignore").rsplit("\n", 1)[0] +
          "\n\n其余差异见本次运行的 report.json。")
