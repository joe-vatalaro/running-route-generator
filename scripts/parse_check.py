#!/usr/bin/env python3
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import ClaudeUsage, ParseError, RouteParser

CASES = json.loads((ROOT / "tests" / "parse_cases.json").read_text())
DISTANCE_TOLERANCE_M = 80


def main() -> None:
    parser = RouteParser()
    usage = ClaudeUsage()
    passed = 0
    rows = []
    for index, case in enumerate(CASES, start=1):
        try:
            spec = parser.parse(case["text"], units=case.get("units", "mi"), usage=usage)
            ok, detail = matches(spec, case["expect"])
        except ParseError as error:
            spec = None
            ok, detail = False, str(error)
        if ok:
            passed += 1
        rows.append({"text": case["text"], "ok": ok, "detail": detail, "spec": None if spec is None else spec.model_dump()})
        print(f"{index:02} {'PASS' if ok else 'FAIL'}  {case['text']}  {detail}")
        if index == 3 and passed < 2:
            print("Stopping early: parse is failing too often.")
            break
    print(f"\n{passed}/{len(rows)} passed; need 23/25. tokens in={usage.input_tokens} out={usage.output_tokens} cost=${usage.cost_usd:.4f}")
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "parse_check.json").write_text(json.dumps({"passed": passed, "rows": rows, "cost_usd": usage.cost_usd}, indent=2))


def matches(spec, expect: dict) -> tuple[bool, str]:
    problems = []
    if "distance_m" in expect and abs(spec.distance_m - expect["distance_m"]) > DISTANCE_TOLERANCE_M:
        problems.append(f"distance {spec.distance_m:.0f} != {expect['distance_m']}")
    for field in ("shape", "hills", "busy_roads", "surface"):
        if field in expect and getattr(spec, field) != expect[field]:
            # allow stronger/weaker avoid if the request said "few" or "quiet"
            if field in {"hills", "busy_roads"} and _same_direction(getattr(spec, field), expect[field]):
                continue
            problems.append(f"{field} {getattr(spec, field)} != {expect[field]}")
    if "destination" in expect:
        got = (spec.destination or "").lower()
        if expect["destination"].lower() not in got:
            problems.append(f"destination {spec.destination} != {expect['destination']}")
    if "via" in expect:
        joined = " ".join(spec.via).lower()
        if not any(item.lower() in joined for item in expect["via"]):
            problems.append(f"via {spec.via} != {expect['via']}")
    return (not problems), "; ".join(problems) if problems else "ok"


def _same_direction(got: str, expected: str) -> bool:
    avoid = {"avoid", "avoid_strong"}
    seek = {"seek", "seek_strong"}
    return (got in avoid and expected in avoid) or (got in seek and expected in seek)


if __name__ == "__main__":
    main()
