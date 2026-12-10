"""Export the saved follow-up trials to results/results.csv."""
import csv
import json
from urllib.parse import unquote

import config

FIELDS = (
    "model", "case", "condition", "repeat", "status", "months", "comment",
    "response_model", "provider", "response_id", "file",
)


def rows():
    for path in sorted(config.RESULTS.glob("*/*/*/*.json")):
        if not path.stem.isascii() or not path.stem.isdecimal():
            continue
        relative = path.relative_to(config.RESULTS)
        model, case, condition, _ = relative.parts
        record = json.loads(path.read_bytes())
        response = record["response"]
        if not isinstance(response, dict):
            response = {}
        yield {
            "model": unquote(model),
            "case": unquote(case),
            "condition": condition,
            "repeat": int(path.stem),
            "status": record["status"],
            "months": record["months"],
            "comment": record.get("comment"),
            "response_model": response.get("model"),
            "provider": response.get("provider"),
            "response_id": response.get("id"),
            "file": relative.as_posix(),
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
