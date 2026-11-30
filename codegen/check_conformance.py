#!/usr/bin/env python3
"""Validate conformance/cases/*.json against spec/ir.json and the fixtures.

Per case: the format in conformance/README.md; the operation exists; the mode
suits it; depends_on_unreleased matches the IR status; params are wire names
of the operation's params type; expected requests use the operation's method
and path; every fixture and $fixture path resolves. Where the expected result
follows from the canned responses alone (one successful response, or pages
and rows of successful responses with no merging), the result checks are
evaluated against those bodies, so a case cannot assert something its own
responses contradict.

    uv run --project codegen python codegen/check_conformance.py
"""

from __future__ import annotations

import json
import sys
from typing import Any

import rows_ref
from common import CONFORMANCE, FIXTURES, BuildError, load_ir

CASES = CONFORMANCE / "cases"
CASE_KEYS = {"id", "description", "operation", "mode", "take", "depends_on_unreleased", "client", "params", "responses", "expect"}
CLIENT_KEYS = {"api_key", "env", "max_retries", "retry_after_cap_seconds", "now"}
EXPECT_KEYS = {"requests", "result", "rows", "meta", "error", "sleeps"}
RESPONSE_KEYS = {"status", "headers", "body", "body_fixture", "body_text", "encoding", "transport_error"}
REQUEST_KEYS = {"method", "path", "query", "json", "headers", "headers_absent"}
CHECK_KINDS = {"equals", "count", "present", "integer_text"}
META_KEYS = {"request_id", "status", "rate_limit_limit", "rate_limit_remaining", "rate_limit_reset", "live_demo_limit", "live_demo_remaining"}
ERROR_KEYS = {"class", "status", "code", "message", "request_id", "details_code", "field", "allowed_values", "retry_after", "partial"}
ERROR_CLASSES = {"validation", "auth", "forbidden", "not_found", "rate_limited", "server", "api", "transport", "usage"}
MODES = {"call", "pages", "iter", "follow", "rows"}
ROWS_KEYS = {"count", "lines"}


class CaseError(Exception):
    pass


def substitute(value: Any) -> Any:
    """Resolve $items and $fixture; $items inside an array is spliced into it."""
    if isinstance(value, list):
        out: list[Any] = []
        for item in value:
            if isinstance(item, dict) and set(item) == {"$items"}:
                out.extend(substitute(item))
            else:
                out.append(substitute(item))
        return out
    if isinstance(value, dict):
        if set(value) == {"$items"}:
            spec = value["$items"]
            if set(spec) != {"prefix", "start", "count", "width"}:
                raise CaseError(f"$items needs prefix, start, count, width: {spec}")
            return [f"{spec['prefix']}{i:0{spec['width']}d}" for i in range(spec["start"], spec["start"] + spec["count"])]
        if set(value) == {"$fixture"}:
            spec = value["$fixture"]
            path = FIXTURES / spec["file"]
            if not path.exists():
                raise CaseError(f"$fixture file {spec['file']} not found")
            return walk(json.loads(path.read_text(encoding="utf-8")), spec["path"], f"$fixture {spec['file']}")
        return {k: substitute(v) for k, v in value.items()}
    return value


def walk(value: Any, path: list, where: str) -> Any:
    for step in path:
        if isinstance(step, int) and isinstance(value, list) and 0 <= step < len(value):
            value = value[step]
        elif isinstance(step, str) and isinstance(value, dict) and step in value:
            value = value[step]
        else:
            raise CaseError(f"{where}: path {path} does not resolve at {step!r}")
    return value


def evaluate(value: Any, check: dict, where: str) -> None:
    kinds = CHECK_KINDS & set(check)
    if set(check) - CHECK_KINDS - {"path"} or len(kinds) != 1 or not isinstance(check.get("path"), list):
        raise CaseError(f"{where}: malformed check {check}")
    kind = kinds.pop()
    try:
        found = walk(value, check["path"], where)
    except CaseError:
        found = None
        resolved = False
    else:
        resolved = True
    if kind == "present":
        actual = resolved and found is not None
        if actual != check["present"]:
            raise CaseError(f"{where}: {check} but the response gives {found!r}")
        return
    if not resolved:
        raise CaseError(f"{where}: {check['path']} does not resolve in the response")
    if kind == "count":
        if not isinstance(found, (list, dict)) or len(found) != check["count"]:
            raise CaseError(f"{where}: {check} but found {len(found) if isinstance(found, (list, dict)) else found!r}")
    elif kind == "equals":
        if not json_equal(found, check["equals"]):
            raise CaseError(f"{where}: {check} but found {found!r}")
    elif kind == "integer_text":
        if isinstance(found, bool) or not isinstance(found, int) or str(found) != check["integer_text"]:
            raise CaseError(f"{where}: {check} but found {found!r}")


def json_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b if isinstance(a, bool) and isinstance(b, bool) else False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    return a == b


def response_body(response: dict) -> Any:
    if "body_fixture" in response:
        path = FIXTURES / response["body_fixture"]
        if not path.exists():
            raise CaseError(f"fixture {response['body_fixture']} not found")
        return json.loads(path.read_text(encoding="utf-8"))
    return response.get("body")


def check_case(path, ir: dict, ops: dict, live_paths: dict) -> None:
    raw = json.loads(path.read_text(encoding="utf-8"))
    unknown = set(raw) - CASE_KEYS
    if unknown:
        raise CaseError(f"unknown keys {sorted(unknown)}")
    if raw.get("id") != path.stem:
        raise CaseError(f"id {raw.get('id')!r} != file stem")
    for key in ("description", "operation", "params", "responses", "expect", "depends_on_unreleased"):
        if key not in raw:
            raise CaseError(f"missing {key}")
    case = substitute(raw)
    mode = case.get("mode", "call")
    if mode not in MODES:
        raise CaseError(f"mode {mode}")
    if "take" in case and mode not in ("pages", "iter"):
        raise CaseError("take is for pages and iter")
    if set(case.get("client", {})) - CLIENT_KEYS:
        raise CaseError(f"unknown client keys {sorted(set(case['client']) - CLIENT_KEYS)}")
    expect = case["expect"]
    outcome = "rows" if mode == "rows" else "result"
    if set(expect) - EXPECT_KEYS or "requests" not in expect or (outcome in expect) == ("error" in expect):
        raise CaseError(f"expect needs requests and exactly one of {outcome} and error")
    if mode != "rows" and "rows" in expect:
        raise CaseError("expect.rows is for mode rows")

    # The operation, its mode and its params.
    params = case["params"]
    if case["operation"] == "live.follow":
        if mode != "follow" or set(params) != {"path", "body"}:
            raise CaseError("live.follow needs mode follow and params {path, body}")
        target = live_paths.get(params["path"])
        unreleased = target is None or target["status"] == "unreleased"
        expected_path = params["path"]
        method = "POST"
    else:
        op = ops.get(case["operation"])
        if op is None:
            raise CaseError(f"unknown operation {case['operation']}")
        if mode == "follow":
            raise CaseError("mode follow is for live.follow")
        if mode in ("pages", "iter") and not op.get("pagination"):
            raise CaseError(f"{op['id']} has no pagination")
        if mode == "iter" and not op["pagination"].get("rows_path"):
            raise CaseError(f"{op['id']} has no rows_path for iter")
        unreleased = op["status"] == "unreleased"
        allowed = set()
        if op.get("params"):
            allowed = {f["name"] for f in ir["types"][op["params"]]["fields"]}
        stray = set(params) - allowed
        if stray:
            raise CaseError(f"params {sorted(stray)} are not fields of {op.get('params')}")
        # A cursor call sends the cursor alone (R25), and a usage-error case may
        # omit a required field on purpose; every other case sets them all.
        required = set()
        if op.get("params"):
            required = {f["name"] for f in ir["types"][op["params"]]["fields"] if f.get("required")}
        missing = required - set(params)
        if missing and "cursor" not in params and (expect.get("error") or {}).get("class") != "usage":
            raise CaseError(f"params miss required fields {sorted(missing)} of {op['params']}")
        expected_path, method = op["path"], op["http_method"]
    if case["depends_on_unreleased"] != unreleased:
        raise CaseError(f"depends_on_unreleased should be {unreleased}")

    # Responses.
    for index, response in enumerate(case["responses"]):
        if set(response) - RESPONSE_KEYS:
            raise CaseError(f"response {index}: unknown keys {sorted(set(response) - RESPONSE_KEYS)}")
        if "transport_error" in response:
            if set(response) != {"transport_error"}:
                raise CaseError(f"response {index}: transport_error stands alone")
            continue
        if "status" not in response:
            raise CaseError(f"response {index}: no status")
        if len({"body", "body_fixture", "body_text"} & set(response)) > 1:
            raise CaseError(f"response {index}: more than one body source")
        if response.get("encoding", "gzip") not in ("gzip", "identity", "corrupt_gzip"):
            raise CaseError(f"response {index}: encoding {response['encoding']}")
        response_body(response)

    # Requests.
    requests = expect["requests"]
    error = expect.get("error")
    if error and error.get("class") == "usage" and mode != "rows":
        if requests:
            raise CaseError("a usage error sends no request")
    else:
        if len(requests) != len(case["responses"]):
            raise CaseError(f"{len(requests)} expected requests for {len(case['responses'])} responses")
    for index, request in enumerate(requests):
        if set(request) - REQUEST_KEYS:
            raise CaseError(f"request {index}: unknown keys {sorted(set(request) - REQUEST_KEYS)}")
        if request["method"] != method or request["path"] != expected_path:
            raise CaseError(f"request {index}: {request['method']} {request['path']} != {method} {expected_path}")
        if method == "GET" and "json" in request:
            raise CaseError(f"request {index}: a GET has no body")
        if method == "POST" and "json" not in request:
            raise CaseError(f"request {index}: a POST needs json")
        query = request.get("query", [])
        if query != sorted(query):
            raise CaseError(f"request {index}: query pairs are not sorted")

    for sleep in expect.get("sleeps", []):
        if set(sleep) not in ({"seconds"}, {"min", "max"}):
            raise CaseError(f"sleep {sleep}")
    if set(expect.get("meta", {})) - META_KEYS:
        raise CaseError(f"unknown meta keys {sorted(set(expect['meta']) - META_KEYS)}")
    if error is not None:
        if set(error) - ERROR_KEYS or error.get("class") not in ERROR_CLASSES:
            raise CaseError(f"error {error}")
        return

    if mode == "rows":
        check_rows(case, ir, ops)
        return

    # Static evaluation where the result is just the canned bodies.
    responses = case["responses"]
    ok = [r for r in responses if "status" in r and 200 <= r["status"] < 300]
    checks = expect["result"]
    if mode in ("call", "follow") and len(responses) >= 1 and len(ok) == 1 and responses[-1] is ok[0]:
        if case["operation"] != "live.follow" and ops[case["operation"]].get("chunking") and len(requests) > 1:
            return  # merged across chunks; runners verify
        value = response_body(ok[0])
        for check in checks:
            evaluate(value, check, "result")
    elif mode in ("pages", "iter") and len(ok) == len(responses):
        pages = [response_body(r) for r in responses]
        if mode == "pages":
            value = pages[: case.get("take", len(pages))]
        else:
            rows_path = ops[case["operation"]]["pagination"]["rows_path"]
            value = [row for page in pages for row in walk(page, rows_path, "rows")]
            value = value[: case.get("take", len(value))]
        for check in checks:
            evaluate(value, check, "result")


def check_rows(case: dict, ir: dict, ops: dict) -> None:
    """A rows case: one successful response, flattened by the reference
    implementation (codegen/rows_ref.py); the expected count and CSV lines
    must be what R29-R31 give for that body."""
    op = ops[case["operation"]]
    if op.get("chunking") and len(case["expect"]["requests"]) > 1:
        raise CaseError("a rows case makes one request")
    responses = case["responses"]
    if len(responses) != 1 or not (200 <= responses[0].get("status", 0) < 300):
        raise CaseError("a rows case has exactly one successful response")
    expected = case["expect"]["rows"]
    if set(expected) - ROWS_KEYS or "count" not in expected:
        raise CaseError(f"expect.rows needs count and may have lines: {expected}")
    spec = ir["rows"].get(op["response"])
    if spec is None:
        raise CaseError(f"{op['response']} has no rows table; expect a usage error instead")
    columns, rows = rows_ref.to_rows(spec, response_body(responses[0]))
    lines = rows_ref.to_csv_lines(columns, rows)
    if expected["count"] != len(rows):
        raise CaseError(f"rows count {expected['count']} != reference {len(rows)}")
    for index, line in expected.get("lines", {}).items():
        position = int(index)
        if not -len(lines) <= position < len(lines):
            raise CaseError(f"rows line {index} is out of range ({len(lines)} lines)")
        if lines[position] != line:
            raise CaseError(f"rows line {index}: {line!r} != reference {lines[position]!r}")


def main() -> int:
    try:
        ir = load_ir()
    except BuildError as exc:
        print(f"check_conformance: {exc}", file=sys.stderr)
        return 1
    ops = {op["id"]: op for op in ir["operations"]}
    live_paths = {op["path"]: op for op in ir["operations"] if op.get("live") and op["live"]["variant"] in ("structured", "options")}
    files = sorted(CASES.glob("*.json"))
    failed = 0
    for path in files:
        try:
            check_case(path, ir, ops, live_paths)
        except (CaseError, KeyError, ValueError, TypeError) as exc:
            failed += 1
            print(f"FAIL {path.name}: {exc}")
    covered = sorted({json.loads(p.read_text())["operation"] for p in files})
    public = sorted(op["id"] for op in ir["operations"] if op["status"] == "public")
    missing = [op for op in public if op not in covered]
    for op in missing:
        failed += 1
        print(f"FAIL no case covers public operation {op}")
    status = "FAILED" if failed else "passed"
    print(f"check_conformance: {status}: {len(files)} cases, {len(covered)} operations covered "
          f"({len(public) - len(missing)}/{len(public)} public)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
