"""Tests for the reference-directory resolution of apicompat.py (framework reference assemblies and package dependencies).

Run: python3 -m unittest scripts/test_apicompat_references.py
"""
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import apicompat  # noqa: E402


def touch(path: pathlib.Path) -> pathlib.Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


class FrameworkReferenceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.dir.name, "dotnet")
        self.packages = pathlib.Path(self.dir.name, "nuget")

    def tearDown(self):
        self.dir.cleanup()

    def test_TargetingPacks_NewestPatchOfTheMajor_ForBothFrameworks(self):
        touch(self.root / "packs/Microsoft.NETCore.App.Ref/10.0.1/ref/net10.0")
        newest = touch(self.root / "packs/Microsoft.NETCore.App.Ref/10.0.9/ref/net10.0")
        touch(self.root / "packs/Microsoft.NETCore.App.Ref/9.0.20/ref/net9.0")
        web = touch(self.root / "packs/Microsoft.AspNetCore.App.Ref/10.0.9/ref/net10.0")

        self.assertEqual([newest, web], apicompat.framework_reference_dirs("net10.0", self.root, self.packages))

    def test_NoPackInRoot_FallsBackToNuGetCache(self):
        cached = touch(self.packages / "microsoft.netcore.app.ref/8.0.11/ref/net8.0")
        web = touch(self.packages / "microsoft.aspnetcore.app.ref/8.0.11/ref/net8.0")

        self.assertEqual([cached, web], apicompat.framework_reference_dirs("net8.0", self.root, self.packages))

    def test_NoPackOfThatMajor_Fails_NamingThePackToInstall(self):
        touch(self.root / "packs/Microsoft.NETCore.App.Ref/11.0.2/ref/net11.0")

        with self.assertRaises(SystemExit) as raised:
            apicompat.framework_reference_dirs("net10.0", self.root, self.packages)

        self.assertIn("Microsoft.NETCore.App.Ref 10.x", str(raised.exception))
        self.assertIn("dotnet-version '10.0.x'", str(raised.exception))

    def test_NothingInstalled_Fails(self):
        with self.assertRaises(SystemExit):
            apicompat.framework_reference_dirs("net10.0", self.root, self.packages)

    def test_ReleaseSortsAbovePrereleases(self):
        self.assertGreater(apicompat.version_key("8.0.0"), apicompat.version_key("8.0.0-rc.1.23419.4"))
        self.assertGreater(apicompat.version_key("8.0.12"), apicompat.version_key("8.0.8"))

    def test_PrereleasePackInCache_LosesToRelease(self):
        touch(self.packages / "microsoft.netcore.app.ref/8.0.0-rc.1/ref/net8.0")
        touch(self.packages / "microsoft.aspnetcore.app.ref/8.0.0-rc.1/ref/net8.0")
        release = touch(self.packages / "microsoft.netcore.app.ref/8.0.0/ref/net8.0")
        web = touch(self.packages / "microsoft.aspnetcore.app.ref/8.0.0/ref/net8.0")

        self.assertEqual([release, web], apicompat.framework_reference_dirs("net8.0", self.root, self.packages))

    def test_DotnetRoot_EnvironmentOverridesExecutableLocation(self):
        with mock.patch.dict("os.environ", {"DOTNET_ROOT": str(self.root)}):
            self.assertEqual(self.root, apicompat.dotnet_root())


class VerdictTests(unittest.TestCase):
    LINE = "Could not resolve reference 'System.Runtime.dll' directly or transitively referenced by 'X.dll' in any of the provided search directories."

    def test_UnresolvedReferenceWithExitZero_IsBroken(self):
        output = self.LINE + "\nAPICompat ran successfully without finding any breaking changes.\n"

        self.assertTrue(apicompat.is_broken(0, output))
        self.assertEqual([self.LINE], apicompat.unresolved_lines(output))

    def test_CleanRun_IsNotBroken(self):
        self.assertFalse(apicompat.is_broken(0, "APICompat ran successfully without finding any breaking changes.\n"))

    def test_BreakCodeAndExitCode_AreBroken(self):
        self.assertTrue(apicompat.is_broken(0, "CP0002: Member 'x' exists"))
        self.assertTrue(apicompat.is_broken(1, ""))

    def test_Main_UnresolvedReference_Returns1AndPrintsTheLine(self):
        result = mock.Mock(returncode=0, stdout=self.LINE + "\nAPICompat ran successfully without finding any breaking changes.\n", stderr="")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(apicompat, "COMPAT", pathlib.Path(tmp)), \
                mock.patch.object(apicompat, "fetch", return_value=pathlib.Path(tmp)), \
                mock.patch.object(apicompat, "paths", return_value=("A", pathlib.Path(tmp), pathlib.Path(tmp))), \
                mock.patch.object(apicompat, "reference_args", return_value=""), \
                mock.patch.object(apicompat, "tool", return_value=result), \
                mock.patch.object(sys, "argv", ["apicompat.py"]), mock.patch("sys.stdout") as out:
            code = apicompat.main()

        self.assertEqual(1, code)
        self.assertIn("Could not resolve reference", "".join(call.args[0] for call in out.write.call_args_list))

    def test_Main_Update_UnresolvedReference_FailsAndKeepsSuppressionFile(self):
        result = mock.Mock(returncode=0, stdout=self.LINE, stderr="")
        with tempfile.TemporaryDirectory() as tmp:
            existing = pathlib.Path(tmp, "A.suppressions.xml")
            existing.write_text("<Suppressions />")
            with mock.patch.object(apicompat, "COMPAT", pathlib.Path(tmp)), mock.patch.object(apicompat, "CACHE", pathlib.Path(tmp)), \
                    mock.patch.object(apicompat, "fetch", return_value=pathlib.Path(tmp)), \
                    mock.patch.object(apicompat, "paths", return_value=("A", pathlib.Path(tmp), pathlib.Path(tmp))), \
                    mock.patch.object(apicompat, "reference_args", return_value=""), \
                    mock.patch.object(apicompat, "tool", return_value=result), \
                    mock.patch.object(sys, "argv", ["apicompat.py", "--update"]), mock.patch("sys.stderr"):
                code = apicompat.main()

            self.assertEqual(1, code)
            self.assertTrue(existing.exists())


class ReferenceArgsTests(unittest.TestCase):
    def test_LeftAndRightComposition(self):
        left, right, sibling = pathlib.Path("L"), pathlib.Path("R"), pathlib.Path("S")
        frameworks = {"net8.0": [pathlib.Path("F8")], "net10.0": [pathlib.Path("F10")]}
        with mock.patch.object(apicompat, "framework_reference_dirs", side_effect=lambda tfm: frameworks[tfm]), \
                mock.patch.object(apicompat, "dependency_dirs", return_value=[pathlib.Path("D")]):
            self.assertEqual(",".join(["L", "S", "F8", "D"]), apicompat.reference_args(left, "net8.0", "p", [sibling]))
            self.assertEqual(",".join(["R", "F10", "D"]), apicompat.reference_args(right, "net10.0", "p"))


class DependencyDirsTests(unittest.TestCase):
    def test_CompileAssetsOfPackages_ResolvedFromRestoreResult(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, packages = pathlib.Path(tmp, "repo"), pathlib.Path(tmp, "nuget")
            obj = touch(repo / "src/Lib/obj")
            lib = touch(packages / "newtonsoft.json/13.0.3/lib/net6.0")
            document = {"packageFolders": {str(packages): {}}, "targets": {"net10.0": {
                "Newtonsoft.Json/13.0.3": {"type": "package", "compile": {"lib/net6.0/Newtonsoft.Json.dll": {}}},
                "Other/1.0.0": {"type": "project", "compile": {"bin/placeholder/Other.dll": {}}},
                "Missing/1.0.0": {"type": "package", "compile": {"lib/net6.0/Missing.dll": {}}}}}}
            (obj / "project.assets.json").write_text(json.dumps(document))

            with mock.patch.object(apicompat, "REPO", repo):
                self.assertEqual([lib], apicompat.dependency_dirs("Lib", "net10.0"))

    def test_NotRestored_ReturnsNothing(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(apicompat, "REPO", pathlib.Path(tmp)):
            self.assertEqual([], apicompat.dependency_dirs("Lib", "net10.0"))


if __name__ == "__main__":
    unittest.main()
