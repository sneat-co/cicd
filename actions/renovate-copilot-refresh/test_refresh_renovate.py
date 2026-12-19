"""Offline regression for datatug-cli#699, including a second base advance."""

import copy
import json
import os
import subprocess
import unittest
from unittest.mock import Mock, patch

from refresh_renovate import main, passing, refresh


class RefreshTest(unittest.TestCase):
    def setUp(self):
        # Expected warning/error annotations must not annotate the test run.
        output = patch("builtins.print")
        output.start()
        self.addCleanup(output.stop)
        gate = patch("refresh_renovate.REQUIRED", "ci-ok")
        gate.start()
        self.addCleanup(gate.stop)
        self.pr = {
            "number": 699, "state": "open", "draft": False, "labels": [],
            "user": {"login": "renovate[bot]"},
            "auto_merge": {"enabled_by": {"login": "renovate[bot]"}},
            "base": {"ref": "main", "repo": {"id": 1}},
            "head": {"ref": "renovate/token", "repo": {"id": 1}, "sha": "fixed"},
        }
        self.fix = {
            "sha": "fixed", "parents": [{}], "author": {"login": "maintainer"},
            "committer": {"login": "web-flow"},
            "commit": {
                "committer": {"date": "2026-12-19T00:36:27Z"},
                "message": "test: update pins\n\nCo-authored-by: copilot-swe-agent[bot] <198982749+Copilot@users.noreply.github.com>",
                "verification": {"verified": True},
            },
        }
        self.gate = {"name": "ci-ok", "app": {"id": 15368}, "conclusion": "success"}
        self.api = {
            "pulls/699/commits?per_page=100": [self.fix],
            "issues/699/timeline?per_page=100": [
                {"event": "copilot_work_started", "actor": {"login": "maintainer"},
                 "created_at": "2026-12-19T00:28:53Z"},
                {"event": "copilot_work_finished", "created_at": "2026-12-19T00:43:56Z"},
            ],
            "commits/fixed/check-runs?filter=latest&per_page=100": {"total_count": 1, "check_runs": [self.gate]},
            "compare/main...fixed?per_page=1": {"behind_by": 2},
            "pulls/699": copy.deepcopy(self.pr),
        }

    def run_refresh(self):
        update = Mock()
        refresh(self.pr, self.api.__getitem__, update)
        return update

    def test_preserves_repair_through_repeated_updates(self):
        self.run_refresh().assert_called_once_with("pulls/699", "fixed")
        self.fix["sha"] = "earlier"
        merge = copy.deepcopy(self.fix)
        merge.update(parents=[{"sha": "earlier"}, {"sha": "base"}], sha="fixed")
        merge["commit"]["message"] = "Merge branch 'main' into renovate/token"
        self.api["pulls/699/commits?per_page=100"].append(merge)
        self.api["compare/main...base?per_page=1"] = {"ahead_by": 0}
        self.run_refresh().assert_called_once_with("pulls/699", "fixed")

        merge["commit"]["verification"]["verified"] = False
        self.run_refresh().assert_not_called()
        merge["commit"]["verification"]["verified"] = True
        merge["committer"]["login"] = "maintainer"
        self.run_refresh().assert_not_called()
        merge["committer"]["login"] = "web-flow"
        self.api["compare/main...base?per_page=1"]["ahead_by"] = 1
        self.run_refresh().assert_not_called()
        merge["commit"]["message"] = "Manual merge"
        self.run_refresh().assert_not_called()

    def test_corroborate_trailer_and_allow_unknown_mergeability(self):
        self.api["pulls/699"]["mergeable"] = None
        self.run_refresh().assert_called_once()
        self.fix["commit"]["committer"]["date"] = "2026-12-19T01:00:00Z"
        self.run_refresh().assert_not_called()
        self.api["issues/699/timeline?per_page=100"] = []
        self.run_refresh().assert_not_called()

    def test_wrong_actor_or_non_github_signature(self):
        self.fix["author"]["login"] = "another-user"
        self.run_refresh().assert_not_called()
        self.fix["author"]["login"] = "Copilot"
        self.fix["committer"]["login"] = "another-user"
        self.run_refresh().assert_not_called()

    def test_skip_without_renovate_opt_in(self):
        for change in [
            {"state": "closed"}, {"draft": True}, {"auto_merge": None},
            {"auto_merge": {"enabled_by": {"login": "someone"}}},
            {"labels": [{"name": "renovate-needs-human"}]}, {"user": {"login": "human"}},
            {"head": dict(self.pr["head"], repo=None)},
            {"head": dict(self.pr["head"], repo={"id": 2})},
            {"head": dict(self.pr["head"], ref="feature")},
            {"base": dict(self.pr["base"], ref="other")},
        ]:
            with self.subTest(change=change):
                refresh(dict(self.pr, **change), self.fail, self.fail)

    def test_skip_unverified_or_manual_edit(self):
        self.fix["commit"]["verification"]["verified"] = False
        self.run_refresh().assert_not_called()
        self.fix["commit"].update(verification={"verified": True}, message="edited by hand")
        self.run_refresh().assert_not_called()

    def test_require_success_from_actions(self):
        for conclusion in (None, "skipped", "cancelled", "failure"):
            self.gate["conclusion"] = conclusion
            self.run_refresh().assert_not_called()
        self.gate.update(conclusion="success", app={"id": 1})
        self.run_refresh().assert_not_called()

    def test_no_loop_or_stale_write(self):
        self.api["pulls/699"]["head"]["sha"] = "newer"
        self.run_refresh().assert_not_called()
        self.api["pulls/699"] = dict(self.pr, auto_merge=None)
        self.run_refresh().assert_not_called()
        self.api["pulls/699"] = self.pr
        self.api["compare/main...fixed?per_page=1"]["behind_by"] = 0
        self.run_refresh().assert_not_called()

    def test_direct_copilot_and_incomplete_history(self):
        self.fix["author"]["login"] = "Copilot"
        self.fix["commit"]["message"] = "fix"
        self.run_refresh().assert_called_once()
        self.fix["sha"] = "older"
        self.run_refresh().assert_not_called()

    def test_conflict_or_ambiguous_checks(self):
        self.api["pulls/699"]["mergeable"] = False
        self.run_refresh().assert_not_called()
        self.api["pulls/699"]["mergeable"] = True
        checks = self.api["commits/fixed/check-runs?filter=latest&per_page=100"]
        checks["total_count"] = 2
        checks["check_runs"].append(self.gate)
        self.run_refresh().assert_not_called()

    def test_concurrent_update_only_tolerated_when_head_changes(self):
        def race(path, head):
            self.api[path] = dict(self.pr, head=dict(self.pr["head"], sha="updated"))
            raise subprocess.CalledProcessError(1, "gh")

        with self.assertRaises(subprocess.CalledProcessError):
            refresh(self.pr, self.api.__getitem__, Mock(side_effect=subprocess.CalledProcessError(1, "gh")))
        refresh(self.pr, self.api.__getitem__, race)

    def test_sweep_continues_after_failure(self):
        with patch.dict(os.environ, GITHUB_REPOSITORY="org/repo", UPDATE_TOKEN="test", PR_HEAD=""), \
                patch("subprocess.check_output", return_value=json.dumps([[self.pr, self.pr]])), \
                patch("refresh_renovate.refresh", side_effect=[subprocess.CalledProcessError(1, "gh"), None]) as run:
            with self.assertRaises(SystemExit) as result:
                main()
            self.assertEqual(result.exception.code, 1)
            self.assertEqual(run.call_count, 2)

    def test_only_write_is_pinned_branch_update(self):
        def read(cmd):
            self.assertNotIn("UPDATE_TOKEN", os.environ)
            self.assertEqual(os.environ["GH_TOKEN"], "read-only")
            path = cmd[2].removeprefix("repos/org/repo/")
            if path == "pulls?state=open&base=main&per_page=100":
                self.assertEqual(cmd[3:], ["--paginate", "--slurp"])
                return json.dumps([[], [self.pr]])
            if "/timeline?" in path:
                self.assertEqual(cmd[3:], ["--paginate", "--slurp"])
                return json.dumps([[], self.api[path]])
            return json.dumps(self.api[path])

        env = dict(GITHUB_REPOSITORY="org/repo", UPDATE_TOKEN="pr-write", GH_TOKEN="read-only")
        with patch.dict(os.environ, env, UPDATE_TOKEN="", PR_HEAD=""), \
                patch("subprocess.check_output", side_effect=read), patch("subprocess.run") as write:
            with self.assertRaisesRegex(SystemExit, "COPILOT_TRIGGER_TOKEN"):
                main()
            write.assert_not_called()
        for target in ("older", "fixed", ""):
            with patch.dict(os.environ, env, PR_HEAD=target), \
                    patch("subprocess.check_output", side_effect=read), patch("subprocess.run") as write:
                main()
                if target == "older":
                    write.assert_not_called()
                    continue
                write.assert_called_once_with(
                    ["gh", "api", "--method", "PUT", "repos/org/repo/pulls/699/update-branch",
                     "-f", "expected_head_sha=fixed"],
                    check=True, env={**os.environ, "GH_TOKEN": "pr-write"})

    def test_generic_and_designated_gates(self):
        def result(*jobs):
            return {"total_count": len(jobs), "check_runs": list(jobs)}

        build = dict(self.gate, name="Build & test")
        skip = dict(self.gate, name="Lint", conclusion="skipped")
        self.assertTrue(passing(result(build, skip), ""))
        self.assertFalse(passing(result(build, skip), "ci-ok"))
        self.assertFalse(passing(result(build, skip), "Lint"))
        self.assertFalse(passing(result(skip), ""))
        self.assertFalse(passing(result(), ""))
        self.assertFalse(passing(dict(result(build), total_count=101), ""))
        self.assertFalse(passing(result(build, dict(skip, conclusion=None)), ""))
        self.assertFalse(passing(result(build, dict(skip, conclusion="failure")), ""))
        self.assertFalse(passing(result(dict(build, app=None)), ""))

    def test_other_default_branch(self):
        self.pr["base"]["ref"] = "release/stable"
        self.api["pulls/699"]["base"]["ref"] = "release/stable"
        self.api["compare/release%2Fstable...fixed?per_page=1"] = {"behind_by": 1}
        with patch("refresh_renovate.BASE", "release/stable"):
            self.run_refresh().assert_called_once_with("pulls/699", "fixed")
