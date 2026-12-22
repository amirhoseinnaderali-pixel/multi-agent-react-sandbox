import os
from pathlib import Path

MODEL_NAME = os.getenv("VMAR_MODEL_NAME", "gemini-2.5-flash")
API_KEY = os.getenv("GEMINI_API_KEY", "")

DATASET_PATH = Path(__file__).parent / "benchmarks" / "example.json"
MAX_ATTEMPTS = 3
MAX_MODEL_CALLS = 24
MAX_TOKENS = 2048
TIMEOUT = 5
MEMORY_LIMIT = 512
CPU_LIMIT = 1.0
PROCESS_LIMIT = 32
MAX_OUTPUT_BYTES = 65536
NUM_AGENTS = 4
RANDOM_SEED = 42
OUTPUT_DIR = Path(__file__).parent / "results"
DOCKER_IMAGE = "python:3.12-slim"
