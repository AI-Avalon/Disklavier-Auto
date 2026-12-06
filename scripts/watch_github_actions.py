"""Poll GitHub Actions runs for a given commit SHA via REST API until all workflows complete."""
from __future__ import annotations

import argparse
import subprocess
import sys
import time

import httpx


def _current_head_sha() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


def watch_runs(repo: str, head_sha: str, timeout_s: int = 360) -> int:
    url = f"https://api.github.com/repos/{repo}/actions/runs?head_sha={head_sha}&per_page=10"
    deadline = time.monotonic() + timeout_s
    seen_any = False

    while time.monotonic() < deadline:
        r = httpx.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=15.0)
        if r.status_code != 200:
            print(f"[WARN] GitHub API returned {r.status_code}; retrying...")
            time.sleep(8)
            continue

        runs = r.json().get("workflow_runs") or []
        if not runs:
            print(f"[WAIT] Waiting for GitHub Actions runs to appear for {head_sha[:7]}...")
            time.sleep(6)
            continue

        seen_any = True
        summary = [f"{run['name']}: {run['status']}/{run.get('conclusion')}" for run in runs]
        print("[STATUS]", " | ".join(summary))

        if all(run["status"] == "completed" for run in runs) and len(runs) >= 2:
            failed = [run for run in runs if run.get("conclusion") != "success"]
            if not failed:
                print(f"[PASS] All {len(runs)} GitHub Actions workflows succeeded for {head_sha[:7]}.")
                return 0
            for f_run in failed:
                print(f"[FAIL] Workflow failed: {f_run['name']} ({f_run['html_url']})")
                jobs_r = httpx.get(f_run["jobs_url"], timeout=15.0)
                if jobs_r.status_code == 200:
                    for job in jobs_r.json().get("jobs", []):
                        if job.get("conclusion") != "success":
                            for step in job.get("steps", []):
                                if step.get("conclusion") not in ("success", "skipped"):
                                    print(f"  - Job '{job['name']}' failed step: {step['name']} ({step.get('conclusion')})")
            return 1

        time.sleep(10)

    print(f"[TIMEOUT] Timed out waiting for GitHub Actions (seen_any={seen_any}).", file=sys.stderr)
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description="Watch GitHub Actions runs for HEAD SHA")
    parser.add_argument("--repo", default="AI-Avalon/Disklavier-Auto")
    parser.add_argument("--sha", default="")
    parser.add_argument("--timeout", type=int, default=360)
    args = parser.parse_args()
    sha = args.sha.strip() or _current_head_sha()
    return watch_runs(args.repo, sha, timeout_s=args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
