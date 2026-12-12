"""Offline integration tests of the same script used by the composite action."""

from pathlib import Path
import os
import subprocess
import sys
import tempfile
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

    def check(self, expected, profile="real.cov", module=".", tags=""):
        result = subprocess.run([sys.executable, CHECK, module, profile, tags], cwd=self.root,
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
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
