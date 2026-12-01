import argparse
import asyncio
from pathlib import Path

from demo.runner import DemoRunner


def evaluate_report(report, expected):
    searches = report["searches"]
    locations = [location for search in searches for location in search["locations"]]
    actual = {(item["file"], item["line"]) for item in locations}
    wanted = {(item["file"], item["line"]) for item in expected}
    complete = (
        report["status"] == "completed"
        and bool(searches)
        and all(
            search["outcome"] == "completed"
            and search["context"].get("analysis_complete")
            for search in searches
        )
    )
    supported = all(
        item["verified"] and item.get("reason", "").strip() for item in locations
    )
    changes = (report.get("extraction") or {}).get("changes", [])
    cited = any(
        "proxies" in evidence["quote"] and evidence.get("final_url")
        for change in changes
        for evidence in change["evidence"]
    )
    success = bool(complete and supported and cited and actual == wanted)
    reason = "верные координаты и источник" if wanted else "нет ложного предупреждения"
    if not complete:
        reason = "ошибка или неполный поиск"
    elif not cited or not supported:
        reason = "нет подтверждающей цитаты или проверенного объяснения"
    elif actual != wanted:
        reason = f"ожидалось {sorted(wanted)}, получено {sorted(actual)}"
    return {"success": success, "reason": reason, "actual": sorted(actual)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the local ParcelWatch demo")
    parser.add_argument(
        "--checkout", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument(
        "--case",
        choices=("parcelwatch",),
        default="parcelwatch",
        help="Local demo project",
    )
    args = parser.parse_args()
    print(asyncio.run(DemoRunner(args.checkout.resolve()).run(args.case)))
