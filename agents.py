import json
import re
import time
import urllib.error
import urllib.request

from config import (
    API_KEY,
    MAX_ATTEMPTS,
    MAX_MODEL_CALLS,
    MAX_TOKENS,
    MODEL_NAME,
    NUM_AGENTS,
)
from evaluate import evaluate_program

METHODS = ("baseline", "debug", "review", "full")


def call_model(prompt, model=MODEL_NAME, max_tokens=MAX_TOKENS):
    started = time.monotonic()
    if not API_KEY:
        return {
            "text": "",
            "input_tokens": None,
            "output_tokens": None,
            "runtime": 0.0,
            "error": "Set GEMINI_API_KEY before a real run.",
        }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": API_KEY},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8"))
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        usage = data.get("usageMetadata", {})
        return {
            "text": "".join(part.get("text", "") for part in parts),
            "input_tokens": usage.get("promptTokenCount"),
            "output_tokens": usage.get("candidatesTokenCount"),
            "runtime": round(time.monotonic() - started, 4),
            "error": "",
        }
    except urllib.error.HTTPError as error:
        message = error.read(2048).decode("utf-8", errors="replace")
        return {
            "text": "",
            "input_tokens": None,
            "output_tokens": None,
            "runtime": round(time.monotonic() - started, 4),
            "error": f"Model API returned HTTP {error.code}: {message}",
        }
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as error:
        return {
            "text": "",
            "input_tokens": None,
            "output_tokens": None,
            "runtime": round(time.monotonic() - started, 4),
            "error": f"Model request failed: {error}",
        }


def extract_code(text):
    match = re.search(r"```(?:python)?\s*(.*?)```", text or "", re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else (text or "").strip()


def _visible_examples(tests):
    if not tests:
        return "No visible tests are available."
    examples = []
    for number, test in enumerate(tests, start=1):
        examples.append(
            f"Example {number}\nInput:\n{test.get('input', '')}\n"
            f"Expected output:\n{test.get('expected_output', '')}"
        )
    return "\n\n".join(examples)


def _feedback(evaluation):
    lines = [f"Visible-test verdict: {evaluation.get('verdict')}"]
    for test in evaluation.get("test_results", []):
        lines.append(
            f"Test {test['test_number']}: {test['verdict']}; "
            f"expected={test['expected']!r}; actual={test['actual']!r}; "
            f"error={test['error']}"
        )
    return "\n".join(lines)


def generate_code(problem, visible_tests, request_fn=None):
    request_fn = request_fn or call_model
    prompt = (
        "Write a correct Python 3 program for this task. Return only the complete program.\n\n"
        f"Problem:\n{problem}\n\nVisible examples:\n{_visible_examples(visible_tests)}"
    )
    response = dict(request_fn(prompt))
    response["code"] = extract_code(response.get("text", ""))
    return response


def review_code(problem, code, evaluation, request_fn=None):
    request_fn = request_fn or call_model
    prompt = (
        "Review this Python program for errors. Use only the problem and visible-test feedback. "
        "Return a short list of concrete issues; do not write a replacement program.\n\n"
        f"Problem:\n{problem}\n\nProgram:\n{code}\n\n"
        f"Visible-test feedback:\n{_feedback(evaluation)}"
    )
    return dict(request_fn(prompt))


def debug_code(problem, code, evaluation, review="", request_fn=None):
    request_fn = request_fn or call_model
    prompt = (
        "Repair this Python program using only the problem and visible-test feedback. "
        "Return the complete corrected program.\n\n"
        f"Problem:\n{problem}\n\nProgram:\n{code}\n\n"
        f"Reviewer notes:\n{review}\n\nVisible-test feedback:\n{_feedback(evaluation)}"
    )
    response = dict(request_fn(prompt))
    response["code"] = extract_code(response.get("text", ""))
    return response


def _score(evaluation, index):
    return (
        evaluation.get("verdict") == "PASS",
        int(evaluation.get("tests_passed", 0)),
        -index,
    )


def solve_problem(
    problem,
    visible_tests,
    method="full",
    request_fn=None,
    evaluate_fn=None,
    max_attempts=MAX_ATTEMPTS,
    max_model_calls=MAX_MODEL_CALLS,
    num_agents=NUM_AGENTS,
):
    if method not in METHODS:
        raise ValueError(f"Unknown method: {method}")
    request_fn = request_fn or call_model
    if evaluate_fn is None:
        evaluate_fn = evaluate_program

    stats = {
        "attempts": 0,
        "model_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "token_usage_complete": True,
        "budget_exhausted": False,
        "model_error": "",
        "infrastructure_error": False,
        "repair_attempted": False,
        "repair_success": False,
        "candidate_count": 0,
        "runtime": 0.0,
    }
    started = time.monotonic()
    input_total = 0
    output_total = 0
    if request_fn is call_model and not API_KEY:
        stats["model_error"] = "Set GEMINI_API_KEY before a real run."
        stats["token_usage_complete"] = False
        stats["input_tokens"] = None
        stats["output_tokens"] = None
        stats["total_tokens"] = None
        stats["runtime"] = round(time.monotonic() - started, 4)
        return "", {"verdict": "MODEL_ERROR", "tests_passed": 0, "tests_total": len(visible_tests)}, stats

    def counted_request(prompt):
        nonlocal input_total, output_total
        if stats["model_calls"] >= max_model_calls:
            stats["budget_exhausted"] = True
            return {"text": "", "error": "Model-call budget exhausted."}
        stats["model_calls"] += 1
        response = request_fn(prompt, MODEL_NAME, MAX_TOKENS)
        input_tokens = response.get("input_tokens")
        output_tokens = response.get("output_tokens")
        if input_tokens is None or output_tokens is None:
            stats["token_usage_complete"] = False
        else:
            input_total += int(input_tokens)
            output_total += int(output_tokens)
        if response.get("error"):
            stats["model_error"] = response["error"]
        return response

    candidate_count = num_agents if method == "full" else 1
    candidates = []
    for _ in range(candidate_count):
        if stats["model_calls"] >= max_model_calls:
            stats["budget_exhausted"] = True
            break
        stats["attempts"] += 1
        generated = generate_code(problem, visible_tests, counted_request)
        if generated.get("error"):
            continue
        code = generated.get("code", "")
        if not code:
            stats["model_error"] = "The model returned no program."
            continue
        stats["candidate_count"] += 1
        evaluation = evaluate_fn(code, visible_tests)
        candidates.append({"code": code, "evaluation": evaluation})
        if evaluation.get("verdict") == "INFRASTRUCTURE_ERROR":
            stats["infrastructure_error"] = True
            break

    if not candidates:
        stats["runtime"] = round(time.monotonic() - started, 4)
        usage_complete = stats["token_usage_complete"] and stats["model_calls"] > 0
        stats["token_usage_complete"] = usage_complete
        stats["input_tokens"] = input_total if usage_complete else None
        stats["output_tokens"] = output_total if usage_complete else None
        stats["total_tokens"] = (
            input_total + output_total if usage_complete else None
        )
        return "", {"verdict": "MODEL_ERROR", "tests_passed": 0, "tests_total": len(visible_tests)}, stats

    selected_index = max(
        range(len(candidates)),
        key=lambda index: _score(candidates[index]["evaluation"], index),
    )
    code = candidates[selected_index]["code"]
    evaluation = candidates[selected_index]["evaluation"]

    if stats["infrastructure_error"]:
        evaluation = next(
            item["evaluation"] for item in candidates
            if item["evaluation"].get("verdict") == "INFRASTRUCTURE_ERROR"
        )

    best_code, best_evaluation = code, evaluation
    current_code, current_evaluation = code, evaluation
    initial_failed = evaluation.get("verdict") not in ("PASS", "NO_TESTS")
    repair_limit = 1 if method == "review" else max_attempts
    should_repair = method in ("debug", "review", "full")

    if method == "review" and not stats["infrastructure_error"]:
        reviewed = review_code(problem, code, evaluation, counted_request)
        if reviewed.get("error"):
            stats["model_error"] = reviewed["error"]
            repair_limit = 0
        if evaluation.get("verdict") == "PASS":
            repair_limit = 0

    for _ in range(repair_limit if should_repair else 0):
        if current_evaluation.get("verdict") in ("PASS", "NO_TESTS", "INFRASTRUCTURE_ERROR"):
            break
        if stats["model_calls"] >= max_model_calls:
            stats["budget_exhausted"] = True
            break
        review = ""
        if method == "full":
            reviewed = review_code(
                problem, current_code, current_evaluation, counted_request
            )
            if reviewed.get("error"):
                stats["model_error"] = reviewed["error"]
                break
            review = reviewed.get("text", "")
            if stats["model_calls"] >= max_model_calls:
                stats["budget_exhausted"] = True
                break
        stats["repair_attempted"] = True
        stats["attempts"] += 1
        repaired = debug_code(
            problem, current_code, current_evaluation, review, counted_request
        )
        if repaired.get("error"):
            stats["model_error"] = repaired["error"]
            break
        repaired_code = repaired.get("code", "")
        if not repaired_code:
            stats["model_error"] = "The model returned no repaired program."
            break
        stats["candidate_count"] += 1
        repaired_evaluation = evaluate_fn(repaired_code, visible_tests)
        if repaired_evaluation.get("verdict") == "INFRASTRUCTURE_ERROR":
            stats["infrastructure_error"] = True
            best_evaluation = repaired_evaluation
            break
        if _score(repaired_evaluation, 0)[:2] > _score(best_evaluation, 0)[:2]:
            best_code, best_evaluation = repaired_code, repaired_evaluation
        current_code, current_evaluation = repaired_code, repaired_evaluation
        if initial_failed and repaired_evaluation.get("verdict") == "PASS":
            stats["repair_success"] = True
        if repaired_evaluation.get("verdict") == "PASS":
            best_code, best_evaluation = repaired_code, repaired_evaluation
            break

    code, evaluation = best_code, best_evaluation

    stats["runtime"] = round(time.monotonic() - started, 4)
    usage_complete = stats["token_usage_complete"] and stats["model_calls"] > 0
    stats["token_usage_complete"] = usage_complete
    stats["input_tokens"] = input_total if usage_complete else None
    stats["output_tokens"] = output_total if usage_complete else None
    stats["total_tokens"] = (
        input_total + output_total if usage_complete else None
    )
    return code, evaluation, stats
