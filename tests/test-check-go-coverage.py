"""Offline integration tests of the same script used by the composite action."""

from pathlib import Path
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

CHECK = Path(__file__).resolve().parents[1] / "actions/check-go-coverage/check.py"


class CoverageCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.env = dict(os.environ, GOWORK="off", GOPROXY="off")
        cls.git("init", "-q")
        cls.source("go.mod", "module fixture\n\ngo 1.22\n")
        cls.source("branch.go", "package fixture\nfunc Value(ok bool) int { if ok { return 1 }; return 0 }\n")
        cls.source("other.go", "package fixture\nfunc Other() int { return 2 }\nfunc Empty() {}\n")
        cls.source("types.go", "package fixture\ntype Example struct{}\n")
        cls.source("branch_test.go", '''package fixture
import "testing"
func TestValues(t *testing.T) {
    if Value(true) != 1 || Value(false) != 0 || Other() != 2 { t.Fatal("wrong values") }
}
''')
        cls.source("part/value.go", "package part\nfunc Value() int { return 7 }\n")
        cls.source("part/value_test.go", """package part
import "testing"
func TestValue(t *testing.T) { if Value() != 7 { t.Fatal("wrong value") } }
""")
        cls.source("part/deep/code.go", "package deep\nfunc Value() int { return 9 }\n")
        cls.source("part/deep/code_test.go", """package deep
import "testing"
func TestValue(t *testing.T) { if Value() != 9 { t.Fatal("wrong value") } }
""")
        cls.source("sub/go.mod", "module nested\n\ngo 1.22\n")
        cls.source("sub/only_test.go", '//go:build extra\n\npackage nested\nimport "testing"\nfunc TestOK(t *testing.T) {}\n')
        subprocess.run(["go", "test", "-count=1", "-coverprofile=real.cov", "./..."],
                       cwd=cls.root, env=cls.env, check=True)
        cls.rows = (cls.root / "real.cov").read_text().splitlines()[1:]

    @classmethod
    def git(cls, *args):
        subprocess.run(["git", *args], cwd=cls.root, env=cls.env, check=True)

    @classmethod
    def source(cls, name, body):
        path = cls.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(body)
        cls.git("add", name)

    def check(self, expected, profile="real.cov", module=".", tags="", subtree=None, minimum=None, **env):
        cmd = [sys.executable, CHECK, module, profile, tags]
        if subtree is not None or minimum is not None:
            cmd.append(subtree or "")
        if minimum is not None:
            cmd.append(minimum)
        result = subprocess.run(cmd, cwd=self.root, env=dict(self.env, **env),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertEqual(result.returncode == 0, expected, result.stdout)
        return result.stdout

    def profile(self, *rows, mode="set"):
        path = self.root / "input.cov"
        path.write_text("\n".join(["mode: " + mode, *rows]) + "\n")
        return path

    def test_real_profile_and_uninstrumented_types(self):
        self.assertFalse(any("types.go:" in r for r in self.rows))
        self.assertTrue(any(r.endswith(" 0 0") for r in self.rows))
        self.assertIn("zero uncovered", self.check(True))
        self.assertIn("zero uncovered", self.check(True, subtree=""))

    def test_reusable_workflow_coverage_is_opt_in(self):
        workflow = (CHECK.parents[2] / ".github/workflows/go-ci.yml").read_text()
        self.assertRegex(workflow, r"zero-uncovered-lines:\n(?: +[^\n]+\n)*? +type: boolean\n +default: false")
        test, gate = workflow.split("      - name: Test\n")[1].split("      - name:", 1)
        self.assertIn("ZERO_UNCOVERED_LINES: ${{ inputs.zero-uncovered-lines }}", test)
        self.assertIn("if: ${{ inputs.zero-uncovered-lines || inputs.minimum-coverage }}", gate)
        self.assertRegex(gate, r"uses: sneat-co/cicd/actions/check-go-coverage@[a-f0-9]{40}\n")
        self.assertIn("module: ${{ inputs.working-directory }}", gate)
        self.assertIn("profile: ${{ runner.temp }}/go-coverage.out", gate)
        self.assertIn("-coverpkg=./...", test)
        script = textwrap.dedent(test.split("run: |\n")[1])
        self.assertIn("minimum: ${{ inputs.zero-uncovered-lines && '1/1' || inputs.minimum-coverage }}", gate)
        for enabled, minimum in (("false", ""), ("true", ""), ("false", "2/3")):
            with self.subTest(enabled=enabled, minimum=minimum), tempfile.TemporaryDirectory() as work:
                env = dict(self.env, RUNNER_TEMP=work, ZERO_UNCOVERED_LINES=enabled, MINIMUM=minimum)
                result = subprocess.run(["bash", "-ec", script], cwd=self.root, env=env,
                                        stdout=subprocess.PIPE, text=True, check=True)
                self.assertRegex(result.stdout, r"(?m)^ok\s+fixture/part/deep\s")
                profile = Path(work) / "go-coverage.out"
                if enabled == "true" or minimum:
                    self.check(True, profile)
                else:
                    self.assertFalse(profile.exists())

    def test_partial_file_or_wrong_statement_count(self):
        rows = [r for r in self.rows if "branch.go:" in r]
        self.assertGreater(len(rows), 1)
        region = rows[0].split()[0]
        remaining = [r for r in self.rows if r != rows[0]]
        for extra in [[], [region + " 99 1"], [region + " 0 1"]]:
            with self.subTest(extra=extra):
                self.assertIn(region, self.check(False, self.profile(*remaining, *extra)))

    def test_same_line_and_combined_counters(self):
        block = next(r for r in self.rows if "branch.go:" in r and r.endswith(" 1 1"))
        missed = block[:-1] + "0"
        rows = [missed if r == block else r for r in self.rows]
        self.assertIn(block.split()[0], self.check(False, self.profile(*rows)))
        for mode in ("set", "atomic", "count"):
            self.check(True, self.profile(*rows, block, mode=mode))
        self.check(False, self.profile(*self.rows, block.split()[0] + " 2 1"))

    def test_statement_floor(self):
        block = next(r for r in self.rows if r.endswith(" 1 1"))
        total = sum(int(r.split()[1]) for r in self.rows)
        rows = [block[:-1] + "0" if r == block else r for r in self.rows]
        profile = self.profile(*rows, *rows)
        floor = f"{total - 1}/{total}"
        self.assertIn("meets", self.check(True, profile, minimum=floor))
        # An increase too small to affect the displayed percentage still fails.
        higher = f"{(total - 1) * 10000 + 1}/{total * 10000}"
        self.assertIn("below", self.check(False, profile, minimum=higher))
        self.check(False, profile, minimum="1/1")
        self.check(True, self.profile(*rows, block), minimum="1/1")
        self.check(False, self.profile(*(r for r in rows if "other.go:" not in r)), minimum=floor)
        for invalid in ("", "0/1", "1/0", "2/1", "-1/4", "99%"):
            with self.subTest(invalid=invalid):
                self.check(False, minimum=invalid)

    def test_invalid_profiles(self):
        self.check(False, "missing.cov")
        for bad in ("", "mode: set\n", "mode: bogus\n" + self.rows[0]):
            (self.root / "bad.cov").write_text(bad)
            self.check(False, "bad.cov")
        for row in ("bad", "fixture/branch.go:0.1,1.2 2 1", "fixture/branch.go:3.1,2.1 1 1",
                    "fixture/branch.go:1.1,1.2 1 -1", "fixture/other.go:1.1,1.2 1 x", "foreign.go:2.1,2.3 1 1"):
            with self.subTest(row=row):
                self.check(False, self.profile(*self.rows, row))

    def test_missing_executable_file_or_package(self):
        for removed, source in [("other.go:", "other.go"), ("fixture/part/", "part/value.go")]:
            rows = [r for r in self.rows if removed not in r]
            self.assertIn(source, self.check(False, self.profile(*rows)))

    def test_subtree_requires_all_descendants_and_only_them(self):
        subprocess.run(["go", "test", "-coverprofile=part.cov", "./part/..."],
                       cwd=self.root, env=self.env, check=True)
        self.assertIn("./part/...", self.check(True, "part.cov", subtree="part"))
        self.assertIn("branch.go", self.check(False, "part.cov"))
        self.assertIn("Unexpected Go source", self.check(False, subtree="part"))
        deep = next(r for r in self.rows if "/deep/code.go:" in r)
        rest = [r for r in self.rows if r.startswith("fixture/part/") and r != deep]
        for extra in [[], [deep[:-1] + "0"]]:
            self.assertIn(deep.split()[0], self.check(False, self.profile(*rest, *extra), subtree="part"))
        self.assertIn("./part/deep/...", self.check(True, self.profile(deep), subtree="part/deep"))

    def test_subtree_rejects_nonliteral_paths_symlinks_and_nested_modules(self):
        alias = self.root / "alias"
        alias.symlink_to("part", target_is_directory=True)
        try:
            for path in [".", "../part", "part/../part", str(self.root / "part"), "p*",
                         "part/...", "p...t", "missing", "alias", "alias/deep", "sub"]:
                with self.subTest(path=path):
                    self.assertIn("Invalid coverage subtree", self.check(False, subtree=path))
        finally:
            alias.unlink()
        manifest = self.root / "part/nested/go.mod"
        manifest.parent.mkdir()
        manifest.write_text("module nested\n\ngo 1.22\n")
        try:
            self.assertIn("Invalid coverage subtree", self.check(False, subtree="part"))
            self.git("add", "part/nested/go.mod")
            self.assertIn("Invalid coverage subtree", self.check(False, subtree="part"))
        finally:
            self.git("rm", "-q", "-f", "--ignore-unmatch", "part/nested/go.mod")
            manifest.unlink(missing_ok=True)

    def test_subtree_catches_hidden_descendants(self):
        self.source("part/deep/hidden.go", "//go:build extra\n\npackage deep\nfunc Hidden() {}\n")
        try:
            self.assertIn("hidden.go", self.check(False, subtree="part"))
        finally:
            self.git("rm", "-q", "-f", "part/deep/hidden.go")

    def test_module_from_a_logical_working_directory(self):
        with tempfile.TemporaryDirectory() as work:
            link = Path(work) / "logical"
            link.symlink_to(self.root, target_is_directory=True)
            self.check(True, PWD=str(link))

    def test_hidden_build_variant_and_module_inventory(self):
        self.source("variant.go", "//go:build extra\n\npackage fixture\nfunc Extra() bool { return true }\n")
        try:
            self.assertIn("variant.go", self.check(False))
            self.assertIn("variant.go", self.check(False, tags="extra"))
        finally:
            self.git("rm", "-q", "-f", "variant.go")

    def test_nested_test_only_module_needs_selected_tests_and_header(self):
        self.check(True, self.profile(), "sub", "extra")
        self.check(False, self.profile(), "sub")
        self.check(False, self.profile(*self.rows), "sub", "extra")
        self.check(False, self.profile(mode="broken"), "sub", "extra")

    def test_production_module_cannot_have_only_zero_statement_rows(self):
        self.source("sub/empty.go", "package nested\nfunc Empty() {}\n")
        try:
            subprocess.run(["go", "test", "-tags=extra", "-coverprofile=empty.cov", "./..."],
                           cwd=self.root / "sub", env=self.env, check=True)
            self.assertIn(" 0 0", (self.root / "sub/empty.cov").read_text())
            self.assertIn("Missing coverage", self.check(False, "empty.cov", "sub", "extra"))
        finally:
            self.git("rm", "-q", "-f", "sub/empty.go")


if __name__ == "__main__":
    unittest.main()
