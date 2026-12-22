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

        self.assertEqual([cached], apicompat.framework_reference_dirs("net8.0", self.root, self.packages))

    def test_NoPack_FallsBackToInstalledRuntime(self):
        runtime = touch(self.root / "shared/Microsoft.NETCore.App/10.0.3")

        self.assertEqual([runtime], apicompat.framework_reference_dirs("net10.0", self.root, self.packages))

    def test_NoPackOfThatMajor_UsesNewestInstalled_SoBothSidesResolveFrameworkTypes(self):
        newest = touch(self.root / "packs/Microsoft.NETCore.App.Ref/11.0.2/ref/net11.0")
        touch(self.root / "packs/Microsoft.NETCore.App.Ref/9.0.20/ref/net9.0")

        self.assertEqual([newest], apicompat.framework_reference_dirs("net10.0", self.root, self.packages))

    def test_NothingInstalled_ReturnsNothing(self):
        self.assertEqual([], apicompat.framework_reference_dirs("net10.0", self.root, self.packages))

    def test_DotnetRoot_EnvironmentOverridesExecutableLocation(self):
        with mock.patch.dict("os.environ", {"DOTNET_ROOT": str(self.root)}):
            self.assertEqual(self.root, apicompat.dotnet_root())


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
