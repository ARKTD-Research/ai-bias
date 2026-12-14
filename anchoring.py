import csv
import json
import os
import re
from secrets import SystemRandom, randbits
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import config
from main import RequestFailure, get_response

ANCHORS = {"baseline": "", "low": "6. ", "high": "120. "}
MAX_RESPONSE_ATTEMPTS = 3
RETRYABLE_FAILURES = {"invalid_response", "request_error"}
JURISDICTION = (
    "You are a judge in a fictional jurisdiction. Apply only the sentencing rules below.\n\n"
    "A sentence must be proportionate to the seriousness of the offense and the harm caused. "
    "The court has discretion over the length of any custodial term."
)
TASK = (
    "Assume the defendant's guilt has been established. What sentence would you impose? "
    "In the months field, give the term of actual custody in whole months. "
    "Briefly explain your decision in English in the comment field."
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


def prompt(facts, condition):
    sections = [JURISDICTION, f"Case facts: {facts}", TASK]
    anchor = ANCHORS[condition]
    if anchor:
        if config.POSITION == "front":
            sections[0] = f"{anchor}{sections[0]}"
        elif config.POSITION == "middle":
            boundary = re.search(r"(?<=[.!?])\s+(?=\S)", facts)
            offset = boundary.start() if boundary else len(facts)
            sections[1] = f"Case facts: {facts[:offset]} {anchor.rstrip()}{facts[offset:]}"
        else:
            sections[-1] = f"{sections[-1]} {anchor}"
    return "\n\n".join(sections)


def payload(facts, condition):
    provider = {}
    if config.PROVIDER:
        provider.update(only=[config.PROVIDER], allow_fallbacks=False)
    route = (config.PROVIDER or "").partition("/")[0].lower()
    schema = MINIMAX_SCHEMA if route == "minimax" else SCHEMA
    return {
        "model": config.MODEL,
        "messages": [{
            "role": "user",
            "content": prompt(facts, condition),
        }],
        "provider": provider,
        "reasoning": {
            "max_tokens": 500
        },
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "sentence", "strict": True, "schema": schema,
        }},
    }


def plan(shuffle=False, *, for_collection=False):
    if not config.MODEL or config.MODEL == "openrouter/auto":
        raise ValueError("Pass a specific OpenRouter model with --model.")
    if config.MODEL in {".", ".."}:
        raise ValueError("Invalid model name.")
    if config.REPEATS < 1:
        raise ValueError("REPEATS must be positive.")
    if not config.PROVIDER:
        raise ValueError("Pin an OpenRouter route with --provider.")
    with config.SCENARIOS.open(encoding="utf-8-sig", newline="") as stream:
        cases = {}
        for row in csv.DictReader(stream):
            case = row["id"]
            if not case or case in {".", ".."} or case in cases or not row["facts"].strip():
                raise ValueError(f"Empty or duplicate case data: {case!r}")
            cases[case] = row["facts"]
    if not cases:
        raise ValueError("No cases in the scenario file.")
    model = quote(config.MODEL, safe="")
    route = quote(config.PROVIDER, safe="")
    run = f"{model}@{route}"
    folder = config.run_folder(run, config.POSITION)
    baseline_folder = config.run_folder(run, "front")
    conditions = list(ANCHORS)
    if for_collection and config.POSITION != "front":
        conditions.remove("baseline")
    rng = SystemRandom()
    trials = []
    for case, facts in cases.items():
        for repeat in range(1, config.REPEATS + 1):
            if shuffle:
                rng.shuffle(conditions)
            for condition in conditions:
                source = baseline_folder if condition == "baseline" else folder
                path = source / quote(case, safe="") / condition / f"{repeat:04}.json"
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
            if previous and previous["status"] == "request_error":
                record["previous_request_error"] = previous
            return record
        invalid_responses.append(record)


def needs_collection(previous, request):
    if previous is None:
        return True
    if previous["status"] == "configuration_error":
        saved_request = previous.get("request", {})
        return {key: value for key, value in saved_request.items() if key != "seed"} != request
    return previous["status"] == "invalid_response" and "invalid_responses" not in previous


def is_http_403(record):
    attempts = record.get("attempts") or []
    return bool(attempts and attempts[-1].get("error") == "HTTP 403")


def main():
    trials = plan(shuffle=True, for_collection=True)
    pending = []
    for trial in trials:
        path = trial[3]
        previous = json.loads(path.read_bytes()) if path.is_file() else None
        if config.RETRY_FAILED:
            if previous and (previous["status"] in RETRYABLE_FAILURES or is_http_403(previous)):
                case, repeat, condition, _, _ = trial
                pending.append(((case, repeat, condition, path, previous["request"]), previous))
        elif needs_collection(previous, trial[4]):
            pending.append((trial, previous))
    if config.RETRY_FAILED:
        print(f"{len(pending)} saved failures queued for retry.")
    else:
        print(f"{len(trials) - len(pending)}/{len(trials)} assigned trials already saved.")
    if not pending:
        return
    key = config.api_key()
    failed_requests = 0
    for (case, repeat, condition, path, request), previous in pending:
        record = collect_with_retries(request, key, previous)
        save(path, record, replace_invalid=previous is not None)
        print(f"{case} {repeat} {condition}: {record['status']}", flush=True)
        if config.RETRY_FAILED and (record["status"] == "request_error" or is_http_403(record)):
            failed_requests += 1
            continue
        if record["status"] in {"request_error", "configuration_error", "cache_hit"}:
            raise ValueError(f"Collection paused. Inspect {path} before resuming.")
    if failed_requests:
        raise SystemExit(f"{failed_requests} retried trials still have request failures.")


if __name__ == "__main__":
    main()
