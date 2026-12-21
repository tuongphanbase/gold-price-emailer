"""Save fresh copies of every source page the bot reads.

    python tools/capture_sources.py               # into tests/fixtures/sources
    python tools/capture_sources.py --out fresh   # somewhere else

It runs the checks listed in tests/test_source_samples.py against the live
sites, keeps each answer unchanged, and never sends email. Then
`python -m unittest tests.test_source_samples` (with SOURCE_SAMPLES_DIR set
to the same folder when it is not the default) checks the bot still reads
them.
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import source_samples  # noqa: E402
import test_source_samples as checks  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=source_samples.DEFAULT_DIR)
    args = parser.parse_args()
    out = os.path.abspath(args.out)
    manifest = source_samples.capture(checks.CHECKS, checks.emailer, out,
                                      getattr(checks, "RECORDED_FUNCTIONS", ()))
    failed = [n for n, c in manifest["checks"].items() if c["status"] != "answered"]
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### Source pages fetched\n\n")
            for name, c in manifest["checks"].items():
                mark = c["status"] + (f" ({c['error']})" if c["error"] else "")
                f.write(f"- **{name}**: {mark}, {len(c['requests'])} answer(s)\n")
    for name in failed:
        print(f"::warning::No answer from {name}: {manifest['checks'][name]['error']}")
    print(f"Saved to {out}: {len(manifest['responses'])} answer(s), {len(failed)} source(s) did not answer")


if __name__ == "__main__":
    main()
