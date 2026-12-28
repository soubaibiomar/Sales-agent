"""
Stages 10 and 16: verify a named slice of the regression run (from its JUnit XML). PASS only
if at least one selected test executed and every selected test passed; a skipped mandatory
test counts as not passed.
"""
import argparse

from common import check_junit_subset


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--junit", required=True)
    ap.add_argument("--select", required=True, help="regex on the test node id")
    ap.add_argument("--label", default="selected tests")
    a = ap.parse_args()
    return check_junit_subset(a.junit, a.select, a.label)


if __name__ == "__main__":
    raise SystemExit(main())
