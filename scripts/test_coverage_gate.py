"""Tests for the coverage gate (scripts/coverage-gate.py), including BL-20: a clone whose own path contains
/src/TabTabGo.Storage must still merge each source file on one key and exclude only test sources.

Run: python3 -m unittest scripts/test_coverage_gate.py
"""
import pathlib
import subprocess
import sys
import tempfile
import unittest
from xml.sax.saxutils import quoteattr

GATE = pathlib.Path(__file__).resolve().parent / "coverage-gate.py"


def report(classes):
    """A minimal Cobertura report; classes = [(filename, [(line, hits, condition-coverage or None), ...]), ...]."""
    body = []
    for filename, lines in classes:
        rows = "".join(
            f'<line number="{n}" hits="{h}"' + (f' branch="True" condition-coverage="{c}"' if c else "") + " />"
            for n, h, c in lines)
        body.append(f"<class filename={quoteattr(filename)}><lines>{rows}</lines></class>")
    return f"<coverage><packages><package><classes>{''.join(body)}</classes></package></packages></coverage>"


class CoverageGateTests(unittest.TestCase):
    def run_gate(self, files, projects):
        """files = {report file name: xml}; projects = test project names (each references coverlet.MTP) of a fake repository."""
        with tempfile.TemporaryDirectory() as root:
            repo, results = pathlib.Path(root, "repo"), pathlib.Path(root, "coverage")
            for name in projects:
                (repo / "tests" / name).mkdir(parents=True)
                (repo / "tests" / name / f"{name}.csproj").write_text('<PackageReference Include="coverlet.MTP" />')
            # the TestKit has no coverlet.MTP reference and no report
            (repo / "tests" / "X.TestKit").mkdir(parents=True)
            (repo / "tests" / "X.TestKit" / "X.TestKit.csproj").write_text("<Project />")
            results.mkdir()
            for name, xml in files.items():
                (results / name).write_text(xml)
            return subprocess.run([sys.executable, str(GATE), str(results), "--repo", str(repo)], text=True, capture_output=True)

    def gate(self, *reports):
        names = [f"P{i}" for i in range(len(reports))]
        files = {f"{n}.coverage.cobertura.221225101010{i:03}.xml": xml for i, (n, xml) in enumerate(zip(names, reports))}
        return self.run_gate(files, names)

    def test_PrefixedReportPerProject_Passes(self):
        good = report([("/h/src/TabTabGo.Storage/src/TabTabGo.Storage/A.cs", [(1, 1, None)])])

        result = self.run_gate({"A.coverage.cobertura.1.xml": good, "B.coverage.cobertura.2.xml": good}, ["A", "B"])

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("line coverage   100.00%", result.stdout)

    def test_MissingReport_Fails(self):
        good = report([("/h/src/TabTabGo.Storage/src/TabTabGo.Storage/A.cs", [(1, 1, None)])])

        result = self.run_gate({"A.coverage.cobertura.1.xml": good}, ["A", "B"])

        self.assertNotEqual(0, result.returncode)
        self.assertIn("no report for B", result.stdout + result.stderr)

    def test_DuplicateReport_Fails(self):
        good = report([("/h/src/TabTabGo.Storage/src/TabTabGo.Storage/A.cs", [(1, 1, None)])])

        result = self.run_gate({"A.coverage.cobertura.1.xml": good, "A.coverage.cobertura.2.xml": good}, ["A"])

        self.assertNotEqual(0, result.returncode)
        self.assertIn("2 reports for A", result.stdout + result.stderr)

    def test_UnprefixedReport_Fails(self):
        good = report([("/h/src/TabTabGo.Storage/src/TabTabGo.Storage/A.cs", [(1, 1, None)])])

        result = self.run_gate({"A.coverage.cobertura.1.xml": good, "coverage.cobertura.2.xml": good}, ["A"])

        self.assertNotEqual(0, result.returncode)
        self.assertIn("attributed to 0 test projects", result.stdout + result.stderr)

    def test_CloneUnderSrcParent_MergesAbsoluteRelativeAndWindowsPaths(self):
        # BL-20: with .index() the absolute path keyed on "src/TabTabGo.Storage-v8/src/...", so the file counted twice
        # (line 75 %, branch 50 % here instead of 100 %).
        source = "src/TabTabGo.Storage/Paths/StoragePath.cs"
        result = self.gate(
            report([(f"/home/dev/src/TabTabGo.Storage-v8/{source}", [(1, 1, None), (2, 0, "50% (1/2)")])]),
            report([(source, [(2, 3, "100% (2/2)")])]),
            report([("D:\\a\\TabTabGo.Storage\\TabTabGo.Storage\\src\\TabTabGo.Storage\\Paths\\StoragePath.cs",
                     [(1, 1, None)])]),
        )

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("line coverage   100.00%", result.stdout)
        self.assertIn("branch coverage 100.00%", result.stdout)

    def test_TestSources_ExcludedOnRepositoryPart_NotOnClonePath(self):
        # A parent folder named "Tests" used to exclude every file; test and TestKit sources still never count, and
        # third-party sources (coverlet.MTP) are ignored.
        clone = "/home/Tests/src/TabTabGo.Storage-v8"
        result = self.gate(report([
            (f"{clone}/src/TabTabGo.Storage.Services/ImageService.cs", [(1, 1, None), (2, 1, None)]),
            (f"{clone}/tests/TabTabGo.Storage.Services.Tests/ImageServiceTests.cs", [(1, 0, None)]),
            (f"{clone}/tests/TabTabGo.Storage.TestKit/TestImages.cs", [(1, 0, None)]),
            ("/_/src/Docker.DotNet/DockerClient.cs", [(1, 0, None)]),
        ]))

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("line coverage   100.00%", result.stdout)

    def test_BelowThreshold_Fails(self):
        result = self.gate(report([
            ("/home/dev/src/TabTabGo.Storage/src/TabTabGo.Storage/Models/FileUpload.cs",
             [(1, 1, None), (2, 0, None)]),
        ]))

        self.assertNotEqual(0, result.returncode)
        self.assertIn("line coverage    50.00%", result.stdout)
        self.assertIn("below threshold", result.stderr)


if __name__ == "__main__":
    unittest.main()
