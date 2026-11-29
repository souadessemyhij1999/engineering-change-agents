"""Fail (exit 1) when an evaluation summary breaks a threshold.

    python scripts/check_eval.py eval.json configs/eval_thresholds.yaml
"""
import json
import sys

import yaml


def main(result_path: str, thresholds_path: str) -> int:
    s = json.load(open(result_path))["summary"]
    t = yaml.safe_load(open(thresholds_path))
    bad = []
    for k, v in (t.get("min") or {}).items():
        if s.get(k) is None or s[k] < v:
            bad.append(f"{k} = {s.get(k)} (min {v})")
    for k, v in (t.get("max") or {}).items():
        if s.get(k) is None or s[k] > v:
            bad.append(f"{k} = {s.get(k)} (max {v})")
    for line in bad:
        print(f"::error::{line}")
    print("evaluation thresholds:", "FAILED" if bad else "passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
