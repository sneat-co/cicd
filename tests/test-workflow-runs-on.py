#!/usr/bin/env python3
"""The `runs-on` input moves a caller to its own machines only when it asks.

Every job of the workflows below must run on GitHub's `ubuntu-latest` unless
the calling repository is private AND passes `runs-on`. A public repository can
never reach a self-hosted machine, whatever it passes.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = """${{ fromJSON((github.event.repository.private && inputs.runs-on) || '"ubuntu-latest"') }}"""
WORKFLOWS = {
    'cf-deploy.yml': 1,
    'cloudrun-deploy.yml': 1,
    'nx-ci.yml': 1,
    'firestore-collections.yml': 1,
    'go-storage-driver-boundary.yml': 3,
}


def check(name: str, text: str, jobs: int) -> None:
    head, body = text.split('\njobs:\n', 1)
    declared = re.search(r'\n      runs-on:\n((?:        .*\n|\n)+)', head)
    assert declared, f'{name}: no runs-on input'
    # GitHub evaluates expressions even in an input's description, where no
    # context exists, and then rejects the workflow for every caller.
    assert '${{' not in declared[1], f'{name}: expression inside the runs-on input'
    assert re.search(r'^        type: string$', declared[1], re.M), f'{name}: runs-on must be a string'
    assert re.search(r'^        required: false$', declared[1], re.M), f'{name}: runs-on must be optional'
    assert re.search(r'^        default: ""$', declared[1], re.M), f'{name}: runs-on must default to empty'
    # Also counts a job whose runs-on is a YAML list on the next lines.
    found = re.findall(r'^    runs-on:[ ]?(.*)$', body, re.M)
    assert len(found) == jobs, f'{name}: expected {jobs} jobs, found {len(found)}'
    for value in found:
        assert value == GUARD, f'{name}: unguarded runs-on: {value}'


for workflow, count in WORKFLOWS.items():
    source = (ROOT / '.github/workflows' / workflow).read_text()
    check(workflow, source, count)
    # The check itself must notice a lost guard and a changed default.
    for broken in (
        source.replace(GUARD, '${{ fromJSON(inputs.runs-on) }}', 1),
        source.replace(GUARD, 'ubuntu-latest', 1),
        source + '  extra:\n    runs-on:\n      - self-hosted\n    steps: []\n',
        re.sub(r'(\n      runs-on:\n(?:        .*\n)*?        required: )false', r'\1true', source, count=1),
        re.sub(r'(\n      runs-on:\n(?:        .*\n)*?        type: )string', r'\1boolean', source, count=1),
        source.replace('Pass the CI_RUNS_ON variable', 'Pass ${{ vars.CI_RUNS_ON }}', 1),
        re.sub(r'(\n      runs-on:\n(?:        .*\n)*?        default: )""', r"\1'[\"self-hosted\"]'", source, count=1),
    ):
        assert broken != source, f'{workflow}: the negative case changed nothing'
        try:
            check(workflow, broken, count)
        except AssertionError:
            continue
        raise SystemExit(f'{workflow}: a broken workflow passed the check')

print('workflow runs-on input: ok')
