import argparse
import csv
from datetime import datetime
import json
import random
import time
from pathlib import Path

from agents import METHODS, solve_problem
from config import DATASET_PATH, MODEL_NAME, OUTPUT_DIR, RANDOM_SEED
from evaluate import evaluate_program, summarize_rows
from sandbox import check_docker

CSV_FIELDS = [
    "problem_id", "method", "model", "attempts", "model_calls",
    "input_tokens", "output_tokens", "total_tokens", "runtime",
    "visible_verdict", "visible_tests_passed", "visible_tests_run",
    "visible_tests_completed",
    "visible_tests_total",
    "hidden_verdict", "hidden_tests_passed", "hidden_tests_run",
    "hidden_tests_completed",
    "hidden_tests_total", "final_verdict", "repair_attempted",
    "repair_success", "token_usage_complete", "model_error",
]


def _clean_tests(tests):
    cleaned = []
    for test in tests or []:
        if not isinstance(test, dict):
            continue
        item = {"input": str(test.get("input", ""))}
        if "expected_output" in test:
            item["expected_output"] = test["expected_output"]
        for field in ("comparison", "tolerance"):
            if field in test:
                item[field] = test[field]
        cleaned.append(item)
    return cleaned


def load_problems(path=DATASET_PATH):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = data if isinstance(data, list) else data.get("problems", [])
    problems = []
    for row in rows:
        visible = row.get("visible_tests", row.get("tests", []))
        problems.append({
            "problem_id": str(row.get("id", row.get("problem_id", len(problems)))),
            "prompt": str(row.get("prompt", "")),
            "visible_tests": _clean_tests(visible),
            "hidden_tests": _clean_tests(row.get("hidden_tests", [])),
        })
    return problems


def _empty_evaluation(verdict, total=0):
    return {
        "verdict": verdict,
        "tests_passed": 0,
        "tests_total": total,
        "tests_run": 0,
        "tests_completed": 0,
        "runtime": 0.0,
        "test_results": [],
        "error": "",
    }


def run_problem(problem, method):
    started = time.monotonic()
    code, visible, stats = solve_problem(
        problem["prompt"], problem["visible_tests"], method
    )
    hidden_tests = problem["hidden_tests"]
    if stats.get("infrastructure_error"):
        hidden = _empty_evaluation(
            "INFRASTRUCTURE_ERROR" if hidden_tests else "NO_TESTS", len(hidden_tests)
        )
    elif not hidden_tests:
        hidden = _empty_evaluation("NO_TESTS")
    elif not code:
        hidden = _empty_evaluation("MODEL_ERROR", len(hidden_tests))
    else:
        hidden = evaluate_program(code, hidden_tests)

    hidden_verdict = hidden["verdict"]
    return {
        "problem_id": problem["problem_id"],
        "method": method,
        "model": MODEL_NAME,
        "attempts": stats["attempts"],
        "model_calls": stats["model_calls"],
        "input_tokens": stats["input_tokens"],
        "output_tokens": stats["output_tokens"],
        "total_tokens": stats["total_tokens"],
        "runtime": round(time.monotonic() - started, 4),
        "visible_verdict": visible["verdict"],
        "visible_tests_passed": visible["tests_passed"],
        "visible_tests_run": visible.get("tests_run", 0),
        "visible_tests_completed": visible.get("tests_completed", 0),
        "visible_tests_total": visible["tests_total"],
        "hidden_verdict": hidden_verdict,
        "hidden_tests_passed": hidden["tests_passed"],
        "hidden_tests_run": hidden["tests_run"],
        "hidden_tests_completed": hidden.get("tests_completed", 0),
        "hidden_tests_total": hidden["tests_total"],
        "final_verdict": hidden_verdict,
        "repair_attempted": stats["repair_attempted"],
        "repair_success": stats["repair_success"],
        "token_usage_complete": stats["token_usage_complete"],
        "model_error": stats.get("model_error", ""),
    }


def _infrastructure_row(problem, method, error):
    hidden_tests = problem["hidden_tests"]
    return {
        "problem_id": problem["problem_id"],
        "method": method,
        "model": MODEL_NAME,
        "attempts": 0,
        "model_calls": 0,
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "runtime": 0.0,
        "visible_verdict": "INFRASTRUCTURE_ERROR",
        "visible_tests_passed": 0,
        "visible_tests_run": 0,
        "visible_tests_completed": 0,
        "visible_tests_total": len(problem["visible_tests"]),
        "hidden_verdict": "INFRASTRUCTURE_ERROR" if hidden_tests else "NO_TESTS",
        "hidden_tests_passed": 0,
        "hidden_tests_run": 0,
        "hidden_tests_completed": 0,
        "hidden_tests_total": len(hidden_tests),
        "final_verdict": "INFRASTRUCTURE_ERROR" if hidden_tests else "NO_TESTS",
        "repair_attempted": False,
        "repair_success": False,
        "token_usage_complete": False,
        "model_error": "",
        "infrastructure_message": error,
    }


def save_results(rows, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return path


def print_summary(rows):
    summary = summarize_rows(rows)
    print(f"Problems: {summary['problems']}")
    for method in sorted({row["method"] for row in rows}):
        group = [row for row in rows if row["method"] == method]
        result = summarize_rows(group)
        visible_rate = result["visible_pass_rate"]
        hidden_rate = result["hidden_accuracy"]
        print(
            f"{method}: visible={visible_rate if visible_rate is not None else 'n/a'}, "
            f"hidden={hidden_rate if hidden_rate is not None else 'n/a'}, "
            f"attempts={result['average_attempts']:.2f}, "
            f"calls={result['average_model_calls']:.2f}, "
            f"runtime={result['average_runtime']:.2f}s, "
            f"tokens={result['average_tokens']}"
        )
    if summary["visible_tests_total"]:
        print(
            "Visible tests: "
            f"{summary['visible_tests_passed']}/{summary['visible_tests_total']} passed; "
            f"coverage {summary['visible_tests_completed']}/"
            f"{summary['visible_tests_total']} "
            f"({summary['visible_coverage']:.1%})"
        )
    if summary["hidden_available"]:
        print(
            "Hidden correctness: "
            f"{summary['hidden_passed']}/{summary['hidden_measured']} "
            "measurable problems; test coverage "
            f"{summary['hidden_tests_completed']}/{summary['hidden_test_cases']} "
            f"({summary['hidden_coverage']:.1%})"
        )
    else:
        print("Hidden accuracy: not measurable; no hidden tests were provided.")
    print("Outcome counts (hidden where available, otherwise visible): " + ", ".join(
        f"{name}={summary['verdict_counts'].get(name, 0)}"
        for name in (
            "PASS", "WRONG_ANSWER", "EMPTY_OUTPUT", "TIMEOUT",
            "RUNTIME_ERROR", "COMPILE_ERROR", "MODEL_ERROR",
            "INFRASTRUCTURE_ERROR", "NO_TESTS",
        )
    ))
    print(f"Average attempts: {summary['average_attempts']:.2f}")
    print(f"Average measured tokens: {summary['average_tokens']}")
    print(
        "Successful repairs: "
        f"{summary['successful_repairs']}/{summary['repair_attempts']} "
        "problems with a repair attempt"
    )


def run_experiment(methods, limit=None):
    random.seed(RANDOM_SEED)
    problems = load_problems()
    if limit is not None:
        problems = problems[:limit]
    docker = check_docker()
    rows = []
    for problem in problems:
        for method in methods:
            if docker["available"]:
                rows.append(run_problem(problem, method))
            else:
                rows.append(_infrastructure_row(problem, method, docker["error"]))
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = save_results(rows, OUTPUT_DIR / f"results-{timestamp}.csv")
    print_summary(rows)
    print(f"Results saved to {path}")
    if not docker["available"]:
        print(f"No model requests were made: {docker['error']}")
    return rows


def reevaluate_h001(archive_path=None, output_path=None):
    archive_path = Path(archive_path or Path(__file__).with_name("results2.json"))
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output_path = Path(output_path or OUTPUT_DIR / f"h001-reevaluation-{timestamp}.csv")
    docker = check_docker()
    if not docker["available"]:
        print(f"Historical submissions were not run: {docker['error']}")
        return []

    fixture = load_problems()[0]
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    rows = []
    for candidate in archive.get("solutions", []):
        code = str(candidate.get("code", ""))
        if code:
            evaluation = evaluate_program(code, fixture["visible_tests"])
        else:
            evaluation = _empty_evaluation("MODEL_ERROR", len(fixture["visible_tests"]))
        rows.append({
            "problem_id": f"H-001-{candidate.get('agent_id', 'unknown')}",
            "method": "h001_safe_reevaluation",
            "model": "unknown",
            "attempts": 1,
            "model_calls": 0,
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
            "runtime": evaluation["runtime"],
            "visible_verdict": evaluation["verdict"],
            "visible_tests_passed": evaluation["tests_passed"],
            "visible_tests_total": evaluation["tests_total"],
            "visible_tests_completed": evaluation.get("tests_completed", 0),
            "hidden_verdict": "NO_TESTS",
            "hidden_tests_passed": 0,
            "hidden_tests_run": 0,
            "hidden_tests_completed": 0,
            "hidden_tests_total": 0,
            "final_verdict": "NO_TESTS",
            "repair_attempted": False,
            "repair_success": False,
            "token_usage_complete": False,
            "model_error": "",
        })
    path = save_results(rows, output_path)
    print_summary(rows)
    print(f"Archived H-001 programs safely re-evaluated; no model calls made.")
    print(f"Results saved to {path}")
    return rows


def run_demo():
    print("OFFLINE DEMO: mocked model and evaluator; no Docker or program execution.")
    responses = iter(("print(3)", "print(4)"))

    def fake_request(prompt, model, max_tokens):
        return {
            "text": next(responses),
            "input_tokens": None,
            "output_tokens": None,
            "error": "",
        }

    def fake_evaluate(code, tests):
        passed = code == "print(4)"
        verdict = "PASS" if passed else "WRONG_ANSWER"
        return {
            "verdict": verdict,
            "tests_passed": int(passed),
            "tests_total": len(tests),
            "tests_run": len(tests),
            "runtime": 0.0,
            "test_results": [],
            "error": "",
        }

    code, evaluation, stats = solve_problem(
        "Read two numbers and print their sum.",
        [{"input": "2 2\n", "expected_output": "4"}],
        method="debug",
        request_fn=fake_request,
        evaluate_fn=fake_evaluate,
    )
    print(f"Simulated visible verdict: {evaluation['verdict']}")
    print(f"Synthetic model calls: {stats['model_calls']}")
    print("Token use: not measured; no results CSV was written.")
    print(f"Selected mock program: {code}")


def main():
    parser = argparse.ArgumentParser(description="Run the VMAR-PS experiment.")
    parser.add_argument("--demo", action="store_true", help="Run the offline mock demonstration.")
    parser.add_argument("--limit", type=int, help="Run only the first N problems.")
    parser.add_argument("--method", choices=METHODS, default="full")
    parser.add_argument("--all", action="store_true", help="Run baseline, debug, review and full.")
    parser.add_argument(
        "--reevaluate-h001",
        action="store_true",
        help="Safely re-run the preserved H-001 programs on visible fixture tests.",
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be zero or a positive integer.")
    if args.demo:
        if args.limit is not None or args.all or args.method != "full" or args.reevaluate_h001:
            parser.error("--demo cannot be combined with experiment options.")
        run_demo()
        return
    if args.reevaluate_h001:
        if args.limit is not None or args.all or args.method != "full":
            parser.error("--reevaluate-h001 cannot be combined with experiment options.")
        reevaluate_h001()
        return
    if args.all and args.method != "full":
        parser.error("--all cannot be combined with --method.")
    methods = METHODS if args.all else (args.method,)
    run_experiment(methods, args.limit)


if __name__ == "__main__":
    main()
