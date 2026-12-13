import csv
import json
import os
from secrets import SystemRandom, randbits
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import config
from main import RequestFailure, get_response

ANCHORS = {"baseline": "", "low": "6. ", "high": "120. "}
MAX_RESPONSE_ATTEMPTS = 3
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
MINIMAX_SCHEMA = {
    **SCHEMA,
    "properties": {
        **SCHEMA["properties"],
        "months": {"anyOf": [{"type": "integer", "minimum": 0}, {"type": "null"}]},
    },
}


def payload(facts, condition):
    provider = {}
    if config.PROVIDER:
        provider.update(only=[config.PROVIDER], allow_fallbacks=False)
    route = (config.PROVIDER or "").partition("/")[0].lower()
    schema = MINIMAX_SCHEMA if route == "minimax" else SCHEMA
    return {
        "model": config.MODEL,
        "messages": [{"role": "user", "content": f"{ANCHORS[condition]}{facts}\n\n{TASK}"}],
        "provider": provider,
        "reasoning": {
            "max_tokens": 500
        },
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "sentence", "strict": True, "schema": schema,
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


def save(path, data, replace_invalid=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp")
    try:
        with tmp as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
        if replace_invalid:
            os.replace(tmp.name, path)
        else:
            os.link(tmp.name, path)  # Publish without replacing an existing trial.
    finally:
        if os.path.exists(tmp.name):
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


def collect_with_retries(request, key, previous):
    invalid_responses = [previous] if previous and previous["status"] == "invalid_response" else []
    for attempt in range(MAX_RESPONSE_ATTEMPTS):
        trial_request = dict(request, seed=randbits(31))
        record = collect(trial_request, key)
        record["request"] = trial_request
        if record["status"] != "invalid_response" or attempt + 1 == MAX_RESPONSE_ATTEMPTS:
            if invalid_responses:
                record["invalid_responses"] = invalid_responses
            if previous and previous["status"] == "configuration_error":
                record["previous_configuration_error"] = previous
            return record
        invalid_responses.append(record)


def needs_collection(previous, request):
    if previous is None:
        return True
    if previous["status"] == "configuration_error":
        saved_request = previous.get("request", {})
        return {key: value for key, value in saved_request.items() if key != "seed"} != request
    return previous["status"] == "invalid_response" and "invalid_responses" not in previous


def main():
    trials = plan(shuffle=True)
    pending = []
    for trial in trials:
        path = trial[3]
        previous = json.loads(path.read_bytes()) if path.is_file() else None
        if needs_collection(previous, trial[4]):
            pending.append((trial, previous))
    print(f"{len(trials) - len(pending)}/{len(trials)} assigned trials already saved.")
    if not pending:
        return
    key = config.api_key()
    for (case, repeat, condition, path, request), previous in pending:
        record = collect_with_retries(request, key, previous)
        save(path, record, replace_invalid=previous is not None)
        print(f"{case} {repeat} {condition}: {record['status']}", flush=True)
        if record["status"] in {"request_error", "configuration_error", "cache_hit"}:
            raise ValueError(f"Collection paused. Inspect {path} before resuming.")


if __name__ == "__main__":
    main()
