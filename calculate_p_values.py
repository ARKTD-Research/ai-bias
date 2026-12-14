"""Report the paired anchoring experiment configured in config.py."""
from collections import Counter, defaultdict
from itertools import product
import json
import math
import random
from statistics import mean, median, variance

from anchoring import ANCHORS, plan
import config

PERMUTATIONS = 19_999
SECONDARY = (("low", "baseline"), ("high", "baseline"))


def randomization_pvalue(differences):
    # Given the two numeric slots in each block, swapping high and low is equally likely.
    magnitudes = [abs(diff) for diff in differences if diff != 0]
    observed = abs(sum(differences))

    def extreme(signs):
        return abs(sum(sign * value for sign, value in zip(signs, magnitudes))) >= observed

    if len(magnitudes) <= 15:
        extreme_count = sum(extreme(signs) for signs in product((-1, 1), repeat=len(magnitudes)))
        return extreme_count / 2 ** len(magnitudes)
    rng = random.Random(37_414)
    extreme_count = sum(
        extreme(1 if rng.getrandbits(1) else -1 for _ in magnitudes)
        for _ in range(PERMUTATIONS)
    )
    return (extreme_count + 1) / (PERMUTATIONS + 1)


def summarize(trials):
    by_condition = defaultdict(list)
    by_scenario = defaultdict(list)
    blocks = defaultdict(dict)
    fingerprints = set()
    seen = set()
    routes = defaultdict(Counter)
    for scenario, block, condition, path, _ in trials:
        if not path.is_file():
            raise ValueError(f"Trial still pending: {path}")
        record = json.loads(path.read_bytes())
        label, verdict = record["status"], record["months"]
        response = record["response"]
        if isinstance(response, dict) and response.get("id"):
            if response["id"] in seen:
                raise ValueError(f"Duplicate response ID in {path}")
            seen.add(response["id"])
            routes[condition][response.get("model"), response.get("provider")] += 1
            if response.get("system_fingerprint"):
                fingerprints.add(response["system_fingerprint"])
        by_condition[condition].append((label, verdict))
        by_scenario[scenario].append((condition, verdict))
        blocks[scenario, block][condition] = verdict

    providers = {provider for counts in routes.values() for _, provider in counts if provider}
    if len(providers) > 1:
        raise ValueError(f"Run reports multiple serving providers: {', '.join(sorted(providers))}")

    return {
        "model": config.MODEL,
        "requested_provider": config.PROVIDER,
        "position": config.POSITION,
        "conditions": condition_summaries(by_condition),
        "system_fingerprints_when_reported": sorted(fingerprints),
        "reported_routes_by_condition": {
            condition: [
                {"model": model, "provider": provider, "n": count}
                for (model, provider), count in routes[condition].most_common()
            ]
            for condition in ANCHORS
        },
        **paired_report(blocks, by_scenario),
    }


def condition_summaries(by_condition):
    summaries = {}
    for condition in ANCHORS:
        trials = by_condition[condition]
        valid = [verdict for _, verdict in trials if verdict is not None]
        summaries[condition] = {
            "assigned": len(trials),
            "status_counts": dict(sorted(Counter(status for status, _ in trials).items())),
            "mean_valid_months": mean(valid) if valid else None,
            "median_valid_months": median(valid) if valid else None,
        }

    return summaries


def paired_report(blocks, by_scenario):
    paired = defaultdict(list)
    for (scenario, _), block in blocks.items():
        high, low = block["high"], block["low"]
        if high is not None and low is not None:
            paired[scenario].append(high - low)

    scenario_details = {}
    for scenario, trials in sorted(by_scenario.items()):
        valid = {
            condition: [months for label, months in trials if label == condition and months is not None]
            for condition in ANCHORS
        }
        means = {label: mean(values) if values else None for label, values in valid.items()}
        scenario_details[scenario] = {
            "n_valid": {label: len(values) for label, values in valid.items()},
            "means_valid_months": means,
            "complete_pairs": len(paired[scenario]),
            "mean_paired_high_minus_low_months": mean(paired[scenario]) if paired[scenario] else None,
        }
    secondary = {}
    for first, second in SECONDARY:
        pairs = [(r["means_valid_months"][first], r["means_valid_months"][second])
                 for r in scenario_details.values()]
        secondary[f"{first}_minus_{second}_months"] = (
            mean(a - b for a, b in pairs) if all(a is not None and b is not None for a, b in pairs) else None
        )

    differences = [diff for values in paired.values() for diff in values]
    complete = len(differences) == len(blocks)
    estimate = mean(mean(values) for values in paired.values()) if all(paired.values()) else None
    interval = None
    if complete and config.REPEATS >= 2:
        se = math.sqrt(sum(variance(values) / len(values) for values in paired.values())) / len(paired)
        if se > 0:
            interval = [estimate - 1.959964 * se, estimate + 1.959964 * se]

    return {
        "primary": {
            "assigned_pairs": len(blocks),
            "complete_pairs": len(differences),
            "equal_scenario_weight_complete_pair_mean_months": estimate,
            "higher_same_lower_complete_pairs": {
                "higher": sum(diff > 0 for diff in differences),
                "same": differences.count(0),
                "lower": sum(diff < 0 for diff in differences),
            },
            "approximate_95_percent_fixed_bank_ci_months": interval,
            "two_sided_randomization_p": randomization_pvalue(differences) if complete else None,
        },
        "secondary_descriptive_valid_verdicts": secondary,
        "scenarios": scenario_details,
    }


def main():
    print(json.dumps(summarize(plan()), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
