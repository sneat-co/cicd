"""Preserve Copilot fixes when Renovate won't rebase an edited branch."""

import json
import os
import subprocess
from urllib.parse import quote

RENOVATE = "renovate[bot]"
ACTIONS_APP_ID = 15368
BASE = os.environ.get("BASE_BRANCH", "main")
REQUIRED = os.environ.get("REQUIRED_CHECK", "")
COPILOT_TRAILER = "Co-authored-by: copilot-swe-agent[bot] <198982749+Copilot@users.noreply.github.com>"


def eligible(pr, head):
    return (
        pr["state"] == "open"
        and not pr["draft"]
        and pr["base"]["ref"] == BASE
        and pr["head"]["repo"] is not None
        and pr["head"]["repo"]["id"] == pr["base"]["repo"]["id"]
        and pr["head"]["ref"].startswith("renovate/")
        and pr["head"]["sha"] == head
        and pr["user"]["login"] == RENOVATE
        and (pr.get("auto_merge") or {}).get("enabled_by") is not None
        and pr["auto_merge"]["enabled_by"]["login"] == RENOVATE
        and all(label["name"] != "renovate-needs-human" for label in pr["labels"])
    )


def repaired(commits, pr, get):
    # Only skip signed GitHub updates along the first-parent chain. A manual
    # merge must not hide a later edit or an unrelated second parent.
    expected = pr["head"]["sha"]
    for item in reversed(commits):
        commit = item["commit"]
        if item["sha"] != expected or not commit["verification"]["verified"]:
            return False
        author = (item["author"] or {}).get("login")
        github = (item["committer"] or {}).get("login") == "web-flow"
        if len(item["parents"]) == 2:
            message = f"Merge branch '{BASE}' into {pr['head']['ref']}"
            if not github or commit["message"] != message:
                return False
            parent = item["parents"][1]["sha"]
            if get(f"compare/{quote(BASE, safe='')}...{parent}?per_page=1")["ahead_by"]:
                return False
            expected = item["parents"][0]["sha"]
            continue
        if len(item["parents"]) != 1:
            return False
        if author == "Copilot":
            return github
        if not github or not author or COPILOT_TRAILER not in commit["message"].splitlines():
            return False
        # The trailer alone is arbitrary text. Corroborate it with GitHub's
        # Copilot activity for the credited user at the signed commit time.
        when = commit["committer"]["date"]
        active = False
        for event in get(f"issues/{pr['number']}/timeline?per_page=100"):
            if event.get("created_at", "") > when:
                continue
            if event["event"].startswith("copilot_work_"):
                active = (event["event"] == "copilot_work_started" and
                          (event.get("actor") or {}).get("login") == author)
        return active
    return False


def passing(result, required):
    # Fail closed on truncated responses, pending jobs and failed checks.
    # Scoped jobs may skip, but a designated gate must actually pass.
    runs = result["check_runs"]
    if result["total_count"] != len(runs):
        return False
    jobs = [run for run in runs if (run.get("app") or {}).get("id") == ACTIONS_APP_ID]
    if any(job["conclusion"] not in ("success", "skipped", "neutral") for job in jobs):
        return False
    if required:
        gates = [job for job in jobs if job["name"] == required]
        return len(gates) == 1 and gates[0]["conclusion"] == "success"
    return any(job["conclusion"] == "success" for job in jobs)


def refresh(pr, get, update):
    head = pr["head"]["sha"]
    if not eligible(pr, head):
        return
    path = f'pulls/{pr["number"]}'
    commits = get(f"{path}/commits?per_page=100")
    if not repaired(commits, pr, get):
        return
    if not get(f"compare/{quote(BASE, safe='')}...{head}?per_page=1")["behind_by"]:
        return
    if not passing(get(f"commits/{head}/check-runs?filter=latest&per_page=100"), REQUIRED):
        print(f"{path}: no unambiguous passing Actions result for {head}")
        return
    # Recheck opt-in just before the write. GitHub rejects a changed head
    # atomically and refuses conflicts. Only GitHub's auto-merge may land it.
    current = get(path)
    if not eligible(current, head):
        return
    if current.get("mergeable") is False:
        print(f"::warning::{path} conflicts with {BASE}, manual resolution required")
        return
    try:
        update(path, head)
    except subprocess.CalledProcessError:
        # A concurrent main sweep and repair run can see the same head.
        if eligible(get(path), head):
            raise


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ.pop("UPDATE_TOKEN", "")
    target = os.environ.get("PR_HEAD")

    def get(path, *args):
        cmd = ["gh", "api", f"repos/{repo}/{path}"]
        if "/timeline?" in path:
            pages = json.loads(subprocess.check_output(cmd + ["--paginate", "--slurp"]))
            return [event for page in pages for event in page]
        return json.loads(subprocess.check_output(cmd + list(args)))

    def update(path, head):
        if not token:
            raise SystemExit("COPILOT_TRIGGER_TOKEN with Pull requests: write is required")
        print(f"Updating {path} at {head}", flush=True)
        subprocess.run(["gh", "api", "--method", "PUT", f"repos/{repo}/{path}/update-branch",
                        "-f", f"expected_head_sha={head}"], check=True,
                       env={**os.environ, "GH_TOKEN": token})

    pages = get(f"pulls?state=open&base={quote(BASE, safe='')}&per_page=100", "--paginate", "--slurp")
    failed = False
    for page in pages:
        for pr in page:
            if target and target != pr["head"]["sha"]:
                continue
            try:
                refresh(pr, get, update)
            except subprocess.CalledProcessError:
                print(f'::error::Failed to refresh PR #{pr["number"]}')
                failed = True
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
