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
    "--retry-failed", action="store_true", help="Retry saved invalid responses and request errors only"
)
parser.add_argument(
    "-k", "--key", type=str, default="default", help="The API_KEY to be used"
)
parser.add_argument(
    "-r", "--repeat", type=int, default=25, help="Times to repeat the test"
)
args = parser.parse_args()

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
COMPLETED = ROOT / "completed"
SCENARIOS = ROOT / "scenarios.csv"

MODEL = args.model
PROVIDER = args.provider
REPEATS = args.repeat
RETRY_FAILED = args.retry_failed
API_URL = "https://openrouter.ai/api/v1/chat/completions"

def api_key():
    key = KEYS[args.key]
    if not key:
        raise ValueError("Set OPENROUTER_API_KEY before starting collection.")
    return key
