from __future__ import annotations

import csv
import io
from typing import Any

BOM = "\ufeff"


def num(value: Any, digits: int = 2) -> str:
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    rounded = round(number, digits)
    if float(rounded).is_integer():
        return str(int(rounded))
    return f"{rounded:.{digits}f}".rstrip("0").rstrip(".").replace(".", ",")


def csv_bytes(header: list[str], rows: list[list[Any]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if cell is None else cell for cell in row])
    return (BOM + buffer.getvalue()).encode("utf-8")


def campaign_report_csv(report: dict[str, Any]) -> bytes:
    metric_keys: list[str] = report["metric_keys"]
    metrics_meta: dict[str, dict[str, Any]] = report["metrics_meta"]
    bases: list[dict[str, Any]] = report["bases"]
    header = ["Уровень", "Кампания", "Группа объявлений", "Объявление", "Модель атрибуции"]
    header += [metrics_meta[k]["label"] for k in metric_keys]
    for base in bases:
        header.append(f"Изменение к базе «{base['label']}», %")
    rows: list[list[Any]] = []
    for row in report["rows"]:
        values = row["values"]
        line: list[Any] = [
            "Кампания",
            row["campaign_name"],
            "",
            "",
            metrics_meta and report.get("model_label", report.get("model", "")),
        ]
        line += [num(values.get(k), metrics_meta[k].get("precision", 2)) for k in metric_keys]
        for base_item in row.get("bases", []):
            # Single change summary: show the most significant delta of primary metric (cost), else first metric.
            primary = "cost" if "cost" in metric_keys else metric_keys[0]
            delta = base_item["deltas"].get(primary, {})
            line.append(num(delta.get("change_pct"), 1))
        rows.append(line)
        for group in row.get("groups", []):
            gvals = group.get("values", {})
            group_line: list[Any] = ["Группа", row["campaign_name"], group["name"], "", "Директ"]
            for k in metric_keys:
                group_line.append(num(gvals.get(k), metrics_meta[k].get("precision", 2)) if k in gvals else "")
            for _ in bases:
                group_line.append("")
            rows.append(group_line)
            for ad in group.get("ads", []):
                avals = ad.get("values", {})
                ad_line: list[Any] = ["Объявление", row["campaign_name"], group["name"], ad["name"], "Директ"]
                for k in metric_keys:
                    ad_line.append(num(avals.get(k), metrics_meta[k].get("precision", 2)) if k in avals else "")
                for _ in bases:
                    ad_line.append("")
                rows.append(ad_line)
    return csv_bytes(header, rows)


def grouped_report_csv(report: dict[str, Any]) -> bytes:
    """CSV for the configurable grouped report (pre-order tree traversal, inherited grouping columns)."""
    groupings = report["groupings"]
    grouping_labels = [g["label"] for g in groupings]
    metric_keys: list[str] = report["metric_keys"]
    metrics_meta: dict[str, dict[str, Any]] = report["metrics_meta"]
    bases: list[dict[str, Any]] = report["bases"]
    direct_scope = report.get("metric_scope") == "direct"
    model_col = "Директ" if direct_scope else (report.get("model_label") or report.get("model", ""))
    header = ["Уровень вложенности", "Группировка", "Путь", *grouping_labels, "Модель атрибуции"]
    header += [metrics_meta[k]["label"] for k in metric_keys]
    for base in bases:
        header.append(f"Изменение к базе «{base['label']}», %")
    primary = "cost" if "cost" in metric_keys else metric_keys[0]
    rows_out: list[list[Any]] = []

    def walk(node: dict[str, Any], trail: list[str], ancestor_values: list[str]) -> None:
        level = int(node.get("level") or (len(ancestor_values) + 1))
        own_values = [*ancestor_values, node["label"]]
        group_cells = [*own_values, *([""] * max(0, len(grouping_labels) - len(own_values)))]
        trail = [*trail, node["label"]]
        values = node.get("values") or {}
        line: list[Any] = [
            level,
            node.get("grouping_label", ""),
            " / ".join(trail),
            *group_cells[: len(grouping_labels)],
            model_col,
        ]
        line += [num(values.get(k), metrics_meta[k].get("precision", 2)) for k in metric_keys]
        base_by_key = {item.get("key"): item for item in node.get("bases", [])}
        for base in bases:
            base_item = base_by_key.get(base["key"], {})
            delta = (base_item.get("deltas") or {}).get(primary, {})
            line.append(num(delta.get("change_pct"), 1))
        rows_out.append(line)
        for child in node.get("children", []):
            walk(child, trail, own_values)

    for root in report.get("rows", []):
        walk(root, [], [])
    return csv_bytes(header, rows_out)


def slices_csv(report: dict[str, Any]) -> bytes:
    dims: list[dict[str, str]] = report["dimensions"]
    metric_keys: list[str] = report["metric_keys"]
    meta: dict[str, dict[str, Any]] = report["metrics_meta"]
    bases: list[dict[str, Any]] = report["bases"]
    header = [d["label"] for d in dims] + [meta[k]["label"] for k in metric_keys]
    for base in bases:
        header.append(f"Изменение к базе «{base['label']}», %")
    rows_out: list[list[Any]] = []
    for row in report["rows"]:
        line = [row["dimensions"].get(d["key"], "") for d in dims]
        line += [num(row["values"].get(k), meta[k].get("precision", 2)) for k in metric_keys]
        for base_item in row.get("bases", []):
            primary = "cost" if "cost" in metric_keys else metric_keys[0]
            deltas = base_item.get("deltas", {})
            line.append(num((deltas.get(primary) or {}).get("change_pct"), 1))
        rows_out.append(line)
    return csv_bytes(header, rows_out)


def associated_csv(report: dict[str, Any]) -> bytes:
    header = [
        "Кампания",
        "ID кампании",
        "Ассоциированные конверсии",
        "Целевые посетители",
        "Конверсии по последнему источнику (Директ)",
        "Все конверсии с участием кампании",
        "Доля от всех конверсий, %",
        "Источник прямой конверсии",
        "Источники",
    ]
    rows: list[list[Any]] = []
    for row in report["rows"]:
        sources = "; ".join(f"{s['source']}: {num(s['conversions'], 1)}" for s in row.get("sources", []))
        rows.append(
            [
                row["campaign_name"],
                row["campaign_ext"],
                num(row["associated_conversions"], 1),
                num(row["associated_visitors"], 1),
                num(row["direct_conversions"], 1),
                num(row["total_conversions"], 1),
                num(row["share_pct"], 1),
                row.get("primary_source", ""),
                sources,
            ]
        )
    return csv_bytes(header, rows)
