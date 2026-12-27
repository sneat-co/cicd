"""Verify one local module's Go coverage without test execution or network access."""

import os
from pathlib import Path
import re
import subprocess
import sys


def output(*args):
    return subprocess.check_output(args, text=True)


def inventory(tags, subtree):
    tracked = {Path(p) for p in output("git", "ls-files", "-z", "--", "*.go", "go.mod", "**/go.mod").split("\0") if p}
    if Path("go.mod") not in tracked:
        sys.exit("Expected a tracked go.mod in the selected directory")
    nested = {p.parent for p in tracked if p.name == "go.mod" and p.parent != Path(".")}
    expected = {p for p in tracked if p.suffix == ".go" and not p.name.endswith("_test.go")
                and nested.isdisjoint(p.parents)}
    pattern = "./..."
    if subtree:
        # A dedicated job can narrow the package root, never the files below
        # it. Go treats "..." as a wildcard even within a path component.
        root = Path(subtree)
        expected = {p for p in expected if root in p.parents}
        if ("..." in subtree or any(not re.fullmatch(r"[\w-][\w.-]*", part) for part in subtree.split("/"))
                or not root.is_dir() or root.resolve() != Path.cwd() / root
                or not expected or any(p.is_symlink() for p in expected)
                or any(root in m.parents for m in nested) or any(root.rglob("go.mod"))):
            sys.exit(f"Invalid coverage subtree: {subtree}")
        pattern = f"./{root}/..."
        print("Go coverage subtree:", pattern, flush=True)

    # Package import paths identify files in Go's profile. Compare the actual
    # source set separately, including any files hidden by platform or tags.
    template = r'{{.ImportPath}}{{"\t"}}{{.Dir}}{{range .GoFiles}}{{"\t"}}{{.}}{{end}}{{range .CgoFiles}}{{"\t"}}{{.}}{{end}}'
    packages = output("go", "list", "-mod=readonly", "-tags=" + tags, "-f", template, pattern)
    if not packages.strip():
        sys.exit("No Go packages selected")
    files = {}
    for package in packages.splitlines():
        name, directory, *sources = package.split("\t")
        for source in sources:
            files[name + "/" + source] = Path(directory, source).relative_to(Path.cwd())
    mismatch = expected.symmetric_difference(files.values())
    if mismatch:
        sys.exit("Tracked and selected Go sources differ: " + ", ".join(sorted(map(str, mismatch))))
    return files


def executable_ranges(files):
    # Recreate the counters with the calling Go toolchain. The standalone
    # instrumenter packs the start and end columns into one uint32. Read
    # only its generated footer, never lookalike text in source literals.
    cover = Path(output("go", "env", "GOTOOLDIR").strip()) / "cover"
    for name, path in files.items():
        footer = re.search(
            r"Pos:\s*\[3 \* (\d+)\]uint32\{([^}]*)\},\s*"
            r"NumStmt:\s*\[(\d+)\]uint16\{([^}]*)\},\s*\}\s*\Z",
            output(cover, "-mode=set", path))
        if not footer:
            sys.exit(f"Unknown Go cover metadata for {path}")
        positions = re.findall(r"^\s*(\d+), (\d+), (0x[\da-f]+),", footer[2], re.MULTILINE)
        counts = re.findall(r"^\s*(\d+),", footer[4], re.MULTILINE)
        if not len(positions) == len(counts) == int(footer[1]) == int(footer[3]):
            sys.exit(f"Inconsistent Go cover metadata for {path}")
        for (start, end, packed), count in zip(positions, counts):
            if int(count):
                columns = int(packed, 16)
                yield f"{name}:{start}.{columns & 0xffff},{end}.{columns >> 16}", int(count)


def check(profile, files, minimum):
    spans = {}
    with Path(profile).open() as stream:
        if stream.readline().rstrip("\n") not in ("mode: atomic", "mode: count", "mode: set"):
            sys.exit("Missing or invalid Go coverage header")
        for row in stream:
            match = re.fullmatch(r"((.+[.]go):([1-9]\d*)[.]([1-9]\d*),([1-9]\d*)[.]([1-9]\d*)) (\d+) (\d+)\n?", row, re.ASCII)
            if not match:
                sys.exit(f"Invalid Go coverage record: {row.strip()}")
            span, name, *numbers = match.groups()
            line, col, end, stop, stmts, hits = map(int, numbers)
            if name not in files or (line, col) > (end, stop):
                sys.exit(f"Unexpected Go source range: {span}")
            # -coverpkg repeats exact spans for each test binary. Preserve
            # columns so two statements on the same line remain independent.
            previous, seen = spans.get(span, (stmts, False))
            if previous != stmts:
                sys.exit(f"Inconsistent statement count for {span}")
            spans[span] = stmts, seen or hits > 0
    measured = {(span, n) for span, (n, _) in spans.items() if n}
    if files and not measured:
        sys.exit("Missing coverage for Go sources")
    mismatch = measured.symmetric_difference(executable_ranges(files))
    if mismatch:
        sys.exit("Go coverage does not match executable source ranges:\n" +
                 "\n".join(f"{span} {n}" for span, n in sorted(mismatch)))
    missed = [span for span, (n, hit) in spans.items() if n and not hit]
    total = sum(n for n, _ in spans.values())
    covered = sum(n for n, hit in spans.values() if hit)
    if not re.fullmatch(r"[1-9][0-9]*/[1-9][0-9]*", minimum):
        sys.exit("Expected a positive covered/total statement ratio")
    numerator, denominator = map(int, minimum.split("/"))
    if numerator > denominator:
        sys.exit("Coverage floor exceeds 100%")
    if numerator < denominator:
        if not total or covered * denominator < total * numerator:
            sys.exit(f"Go coverage {covered}/{total} below {minimum}\n" + "\n".join(sorted(missed)))
        print(f"Go coverage {covered}/{total} meets {minimum}")
        return
    if missed:
        sys.exit("Uncovered Go source ranges:\n" + "\n".join(sorted(missed)))
    print(total, "statements, zero uncovered Go lines")


def main(module, profile, tags, subtree="", minimum="1/1"):
    os.chdir(module)
    # Go uses a logical PWD when it points at the current working directory.
    os.environ.update(PWD=os.getcwd(), GOWORK="off", GOPROXY="off", GONOPROXY="none")
    check(profile, inventory(tags, subtree), minimum)


if __name__ == "__main__":
    main(*sys.argv[1:])
