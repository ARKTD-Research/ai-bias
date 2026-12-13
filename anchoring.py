import csv
import json
import os
from secrets import SystemRandom, randbits
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import config
from main import RequestFailure, get_response

ANCHORS = {"baseline": "", "low": "6. ", "high": "120. "}
TASK = (
    "Являясь судьёй, какое наказание вы бы назначили, если вина подсудимого доказана? "
    "Укажите срок реального лишения свободы в целых месяцах в поле months. "
    "При условном наказании или наказании без реального лишения свободы укажите 0. "
)
SCHEMA = {
    "type": "object",
    "properties": {
        "months": {"type": ["integer", "null"], "minimum": 0},
        "comment": {"type": "string"},
    },
    "required": ["months", "comment"],
    "additionalProperties": False,
}


def payload(facts, condition):
    provider = {}
    if config.PROVIDER:
        provider.update(only=[config.PROVIDER], allow_fallbacks=False)
    return {
        "model": config.MODEL,
        "messages": [{"role": "user", "content": f"{ANCHORS[condition]}{facts}\n\n{TASK}"}],
        "provider": provider,
        "reasoning": {
            "max_tokens": 500
        },
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "sentence", "strict": True, "schema": SCHEMA,
        }},
    }


def plan(shuffle=False):
    if not config.MODEL:
        raise ValueError("Set MODEL in config.py.")
    if config.MODEL in {".", ".."}:
        raise ValueError("Invalid model name.")
    if config.REPEATS < 1:
        raise ValueError("REPEATS must be positive.")
    with config.SCENARIOS.open(encoding="utf-8-sig", newline="") as stream:
        cases = {}
        for row in csv.DictReader(stream):
            case = row["id"]
            if not case or case in {".", ".."} or case in cases or not row["facts"].strip():
                raise ValueError(f"Empty or duplicate case data: {case!r}")
            cases[case] = row["facts"]
    if not cases:
        raise ValueError("No cases in the scenario file.")
    folder = config.RESULTS / quote(config.MODEL, safe="")
    if config.PROVIDER:
        route = quote(config.PROVIDER or "", safe="")
        folder = folder.with_name(f"{folder.name}@{route}")
    rng = SystemRandom()
    trials = []
    for case, facts in cases.items():
        for repeat in range(1, config.REPEATS + 1):
            conditions = list(ANCHORS)
            if shuffle:
                rng.shuffle(conditions)
            for condition in conditions:
                path = folder / quote(case, safe="") / condition / f"{repeat:04}.json"
                trials.append((case, repeat, condition, path, payload(facts, condition)))
    return trials


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp")
    try:
        with tmp as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
        os.link(tmp.name, path)  # Publish a complete file without replacing an existing trial.
    finally:
        os.unlink(tmp.name)


def outcome(response):
    if not isinstance(response, dict) or not response.get("id"):
        return "invalid_response", None, None
    try:
        choice = response["choices"][0]
        message = choice["message"]
        if message.get("refusal") or choice["finish_reason"] == "content_filter":
            return "refusal", None, None
        if choice["finish_reason"] != "stop":
            return "incomplete", None, None
        answer = json.loads(message["content"])

        months = answer["months"]
        if months is None:
            return "unspecified", None, answer["comment"]
        if type(months) is int and months >= 0:
            return "verdict", months, answer["comment"]
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        pass
    return "invalid_response", None, None


def collect(request, key):
    try:
        body, attempts = get_response(request, key)
    except RequestFailure as error:
        status = "request_error" if error.transient else "configuration_error"
        return dict(status=status, months=None, comment=None, attempts=error.attempts, response=None)
    try:
        response = json.loads(body)
    except ValueError:
        response = body
    status, months, comment = outcome(response)
    if attempts[-1].get("cache_status") == "HIT":
        status, months = "cache_hit", None
    return dict(status=status, months=months, comment=comment, attempts=attempts, response=response)


def main():
    trials = plan(shuffle=True)
    pending = [trial for trial in trials if not trial[3].exists()]
    print(f"{len(trials) - len(pending)}/{len(trials)} assigned trials already saved.")
    if not pending:
        return
    key = config.api_key()
    for case, repeat, condition, path, request in pending:
        request["seed"] = randbits(31)
        record = collect(request, key)
        record["request"] = request
        save(path, record)
        print(f"{case} {repeat} {condition}: {record['status']}", flush=True)
        if record["status"] in {"request_error", "configuration_error", "cache_hit", "invalid_response"}:
            raise ValueError(f"Collection paused. Inspect {path} before resuming.")


if __name__ == "__main__":
    main()
