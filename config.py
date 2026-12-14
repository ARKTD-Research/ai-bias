import argparse
import os
from pathlib import Path
from keys import KEYS

parser = argparse.ArgumentParser()
parser.add_argument(
    "-m", "--model", type=str, default="openrouter/auto", help="The model slug"
)
parser.add_argument(
    "--provider", help="Pin an OpenRouter provider or endpoint slug and disable fallbacks"
)
parser.add_argument(
    "--position", choices=("front", "middle", "end"), default="front",
    help="Where to place the numeric anchor in the prompt",
)
parser.add_argument(
    "--retry-failed", action="store_true", help="Retry saved invalid responses, request errors, and HTTP 403s"
)
parser.add_argument(
    "-k", "--key", type=str, default="default", help="The API_KEY to be used"
)
parser.add_argument(
    "-r", "--repeat", type=int, default=25, help="Times to repeat the test"
)
args = parser.parse_args()

ROOT = Path(__file__).resolve().parent
POSITION = args.position
SCENARIOS = ROOT / "scenarios.csv"

MODEL = args.model
PROVIDER = args.provider
REPEATS = args.repeat
RETRY_FAILED = args.retry_failed
API_URL = "https://openrouter.ai/api/v1/chat/completions"


def run_roots(position):
    return ROOT / "results" / position, ROOT / "completed" / position


RESULTS, COMPLETED = run_roots(POSITION)


def run_search_roots(position):
    results, completed = run_roots(position)
    if position == "front":
        return results, results.parent, completed, completed.parent
    return results, completed


def run_folder(name, position):
    roots = run_search_roots(position)
    for root in roots:
        folder = root / name
        if folder.is_dir():
            return folder
    return roots[0] / name


def api_key():
    key = KEYS[args.key]
    if not key:
        raise ValueError("Set OPENROUTER_API_KEY before starting collection.")
    return key
