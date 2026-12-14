import csv
import json
from urllib.parse import unquote

import config

FIELDS = (
    "model", "position", "case", "condition", "repeat", "status", "months", "comment",
    "response_model", "provider", "response_id", "file",
)


def rows():
    runs = {path.name for root in config.run_search_roots(config.POSITION)
            for path in root.glob("*@*") if path.is_dir()}
    for run in sorted(runs):
        if config.POSITION != "front":
            yield from run_rows(config.run_folder(run, "front"), "front", ("baseline",))
        conditions = ("baseline", "high", "low") if config.POSITION == "front" else ("high", "low")
        yield from run_rows(config.run_folder(run, config.POSITION), config.POSITION, conditions)


def run_rows(folder, position, conditions):
    model = unquote(folder.name.partition("@")[0])
    paths = sorted(path for condition in conditions for path in folder.glob(f"*/{condition}/*.json"))
    for path in paths:
        if not path.stem.isascii() or not path.stem.isdecimal():
            continue
        case, condition, _ = path.relative_to(folder).parts
        record = json.loads(path.read_bytes())
        response = record["response"]
        if not isinstance(response, dict):
            response = {}
        yield {
            "model": model,
            "position": position,
            "case": unquote(case),
            "condition": condition,
            "repeat": int(path.stem),
            "status": record["status"],
            "months": record["months"],
            "comment": record.get("comment"),
            "response_model": response.get("model"),
            "provider": response.get("provider"),
            "response_id": response.get("id"),
            "file": path.relative_to(config.ROOT).as_posix(),
        }


def main():
    records = list(rows())
    config.RESULTS.mkdir(parents=True, exist_ok=True)
    output = config.RESULTS / "results.csv"
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(records)
    print(f"Wrote {len(records)} trials to {output}")


if __name__ == "__main__":
    main()
