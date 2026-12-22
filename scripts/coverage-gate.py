#!/usr/bin/env python3
"""Fail when merged Cobertura coverage of src/ assemblies is below the thresholds (spec FR-9).

Usage: coverage-gate.py <results-dir> [--line 85] [--branch 75] [--repo .]
Reads every *coverage.cobertura*.xml under the directory (coverlet.MTP writes <TestProject>.coverage.cobertura.<stamp>.xml:
tests/Directory.Build.props gives each test project its own prefix, because two test hosts finishing in the same millisecond
used to overwrite each other's report). Test and TestKit assemblies are ignored. Lines and branches are merged per (file, line)
across reports so the same source covered by several test projects counts once.

Fails closed (exit 1) unless every test project that references coverlet.MTP (tests/*/*.csproj) has exactly one report, and every
report belongs to such a project: a missing report, a duplicate (a rerun or a leftover: delete the results directory and rerun)
or an unattributable file would otherwise silently change the figures.
"""
import argparse
import pathlib
import sys
import xml.etree.ElementTree as ET

parser = argparse.ArgumentParser()
parser.add_argument("results")
parser.add_argument("--line", type=float, default=85.0)
parser.add_argument("--branch", type=float, default=75.0)
parser.add_argument("--repo", default=str(pathlib.Path(__file__).resolve().parent.parent))
args = parser.parse_args()

projects = sorted(p.stem for p in (pathlib.Path(args.repo) / "tests").glob("*/*.csproj")
                  if "coverlet.MTP" in p.read_text(encoding="utf-8"))
reports = sorted(pathlib.Path(args.results).rglob("*coverage.cobertura*.xml"))
per_project = {name: [] for name in projects}
problems = []
for report in reports:
    owners = [name for name in projects if report.name.startswith(name + ".coverage.cobertura")]
    if len(owners) != 1:
        problems.append(f"{report.name}: attributed to {len(owners)} test projects; exactly one is required")
    else:
        per_project[owners[0]].append(report.name)
for name, found in per_project.items():
    if not found:
        problems.append(f"no report for {name}: the project did not run or wrote no report")
    elif len(found) > 1:
        problems.append(f"{len(found)} reports for {name} ({', '.join(found)}): a rerun or a leftover is mixed in; "
                        "delete the results directory and rerun")
if problems:
    sys.exit("\n".join(f"coverage-gate: {problem}" for problem in problems))

lines = {}      # (file, number) -> hits
branches = {}   # (file, number) -> (covered, total) maximum seen
for report in reports:
    for cls in ET.parse(report).getroot().iter("class"):
        filename = "/" + cls.get("filename", "").replace("\\", "/")
        # Only this repository's own sources (coverlet.MTP also reports third-party assemblies such as Docker.DotNet, whose
        # deterministic source paths also contain /src/).
        if "/src/TabTabGo.Storage" not in filename:
            continue
        # The same file can be reported with a relative or an absolute path (embedded-source assemblies): merge on the part
        # from the LAST src/TabTabGo.Storage on, so a clone whose own path contains /src/TabTabGo.Storage (for example
        # ~/src/TabTabGo.Storage-v8) still gets one key per file (BL-20).
        filename = filename[filename.rindex("/src/TabTabGo.Storage") + 1 :]
        # Test and TestKit sources are excluded on the repository-relative part, never on the clone's own path.
        if "Tests" in filename or "TestKit" in filename:
            continue
        for line in cls.iter("line"):
            key = (filename, line.get("number"))
            lines[key] = max(lines.get(key, 0), int(line.get("hits", "0")))
            cond = line.get("condition-coverage")
            if cond and "(" in cond:
                covered, total = cond.split("(")[1].rstrip(")").split("/")
                old = branches.get(key, (0, 0))
                branches[key] = (max(old[0], int(covered)), max(old[1], int(total)))

if not lines:
    sys.exit("coverage-gate: no coverage data found")
line_rate = 100.0 * sum(1 for h in lines.values() if h > 0) / len(lines)
total_branches = sum(t for _, t in branches.values())
branch_rate = 100.0 * sum(c for c, _ in branches.values()) / total_branches if total_branches else 100.0
print(f"line coverage   {line_rate:6.2f}%  (gate {args.line}%)")
print(f"branch coverage {branch_rate:6.2f}%  (gate {args.branch}%)")
if line_rate < args.line or branch_rate < args.branch:
    sys.exit("coverage-gate: below threshold")
