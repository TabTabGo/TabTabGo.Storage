#!/usr/bin/env python3
"""Assembly-mode API compatibility check of the v11 assemblies against the 10.0.0 libraries (the v10 line).

v11 may only ADD API relative to v10 (additive-only rule); every break must be a deliberate row in EXACT below. Package
validation compares the package, not the assembly, so this script takes the baseline package's lib assembly and runs
Microsoft.DotNet.ApiCompat.Tool (pinned in .config/dotnet-tools.json) against the freshly built net11.0 assembly.

    python3 scripts/apicompat.py                            # CI: download 10.0.0 from nuget.org (SHA-256 pinned below)
    python3 scripts/apicompat.py --baseline-dir DIR         # local: use DIR/<package>.10.0.0.nupkg built from the v10 worktree
    python3 scripts/apicompat.py --update [--baseline-dir]  # regenerate compat/*.suppressions.xml; every entry must match an
                                                            # EXACT row or the script fails and lists what is unmapped

Build first: dotnet build TabTabGo.Storage.sln -c Release. Downloaded packages are cached under artifacts/apicompat-baseline/
(git-ignored); a --baseline-dir package is extracted fresh on every run and never cached. The 10.0.0 SHA-256 values are recorded
after 10.0.0 is published (see BASELINE_SHA256): without them the download mode refuses to run, so a missing pin can never pass
silently. Known gap: ApiCompat does not report a public field turned into a property as a distinct break the way source
compilers see it; behaviour changes are not API changes at all; both are covered by the README upgrade table and by tests.

Known gap: the left (baseline) side's dependency closure is resolved from the RIGHT project's obj/project.assets.json (newer Core
and EF versions), so a base type or interface that a newer dependency dropped could go unreported (CP0007 / CP0008). Follow-up
(not implemented): resolve the left side from a restore of the baseline packages at the baseline TFM.

Reference assemblies: the Microsoft.NETCore.App / Microsoft.AspNetCore.App targeting packs of the baseline TFM and of the right TFM
must be installed (CI: dotnet-version on actions/setup-dotnet; locally an SDK of that major); a missing pack, or any
'Could not resolve reference' line, fails the run.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile

REPO = pathlib.Path(__file__).resolve().parent.parent
CACHE = REPO / "artifacts" / "apicompat-baseline"
COMPAT = REPO / "compat"
BASELINE = "10.0.0"

# package id, folder under src, baseline lib TFM
PACKAGES = [
    ("TabTabGo.Storage", "TabTabGo.Storage", "net10.0"),
    ("TabTabGo.Storage.Services", "TabTabGo.Storage.Services", "net10.0"),
    ("TabTabGo.Storage.Data.EF", "TabTabGo.Storage.Data.EF", "net10.0"),
    ("TabTabGo.Storage.Aws", "TabTabGo.Storage.Aws", "net10.0"),
    ("TabTabGo.Storage.Azure", "TabTabGo.Storage.AzureStorage", "net10.0"),
    ("TabTabGo.Storage.FileStorage", "TabTabGo.Storage.FileStorage", "net10.0"),
]
RIGHT_TFM = "net11.0"

# Exact suppression targets -> (spec row, reason). A break that is not listed here is NOT auto-labelled: --update fails and
# lists it, so a new break needs a deliberate row (substring rules would have labelled an unrelated change by accident).
# v10 -> v11 has none yet: the v11 line is additive. Add a row here (with the spec id) before accepting any break.
EXACT = {}

# SHA-256 of the published 10.0.0 packages as served by nuget.org (repository-signed, so they differ from the release workflow's
# pack output), so a tampered download or cache cannot change the baseline. Recorded 2026-12-14 per spec §8.5 R-24: the lib/*.dll
# inside each equals the one in release run 49225321993's `packages` artifact. A missing entry means "download mode refuses".
BASELINE_SHA256 = {
    "TabTabGo.Storage": "db97742fb057a887005e24497d0ec307571d7092a91633f46fec2819090dc6a6",
    "TabTabGo.Storage.Services": "cefd8b1f64db592a26295e686ea6690bcdd9b3e4071d7d5f83d33914e0cb8f1e",
    "TabTabGo.Storage.Data.EF": "fc0ebc32333c011b5b3474dfab6c96aeb4f7cd23196e83570d8c4bc5bde5ea9c",
    "TabTabGo.Storage.Aws": "b3b56cb70dd2cc8c35349d609fc95d48571b43e0819a57db9437cb915de3f483",
    "TabTabGo.Storage.Azure": "1c052579ce64300673156843a0309a9c1efa8a1b75c5a9f5e4f6db7d8630602b",
    "TabTabGo.Storage.FileStorage": "4350f6a374a67251b17cc7953cc3ff7748b0b912a52148792a62b3567fe725c3",
}


def tool(*args):
    return subprocess.run(["dotnet", "tool", "run", "apicompat", "--", *args], cwd=REPO, text=True, capture_output=True)


def dotnet_root() -> pathlib.Path:
    """The root of the dotnet installation that runs this build: DOTNET_ROOT, otherwise the folder of the dotnet executable."""
    if os.environ.get("DOTNET_ROOT"):
        return pathlib.Path(os.environ["DOTNET_ROOT"])
    exe = shutil.which("dotnet")
    if exe is None:
        sys.exit("dotnet is not on PATH (and DOTNET_ROOT is not set)")
    return pathlib.Path(exe).resolve().parent


def nuget_packages() -> pathlib.Path:
    return pathlib.Path(os.environ.get("NUGET_PACKAGES") or pathlib.Path.home() / ".nuget" / "packages")


def version_key(name: str):
    """Sort key of a version folder name: numeric parts first, and a release above its own prereleases (8.0.0 > 8.0.0-rc.1)."""
    release, _, prerelease = name.partition("-")
    numbers = [int(part) if part.isdigit() else 0 for part in release.split(".")]
    return numbers, 0 if prerelease else 1, prerelease


def framework_reference_dirs(tfm: str, root: pathlib.Path | None = None, packages: pathlib.Path | None = None):
    """Targeting packs (reference assemblies) of Microsoft.NETCore.App and Microsoft.AspNetCore.App for a target framework.

    The newest patch of the SAME major version, in <root>/packs/<framework>.Ref or in the NuGet cache. There is no fallback to
    another major: the framework types must be resolved on both sides from the matching pack, so a missing pack stops the
    run (exit 1) and names what to install: setup-dotnet's dotnet-version in CI, a SDK of that major locally.
    """
    root = root or dotnet_root()
    packages = packages or nuget_packages()
    major = re.match(r"net(\d+)\.", tfm).group(1)
    found = []
    for framework in ("Microsoft.NETCore.App", "Microsoft.AspNetCore.App"):
        hits = []
        for base in (root / "packs" / f"{framework}.Ref", packages / f"{framework}.Ref".lower()):
            hits = [(version_key(v.name), v / "ref" / tfm) for v in base.glob(f"{major}.*") if (v / "ref" / tfm).is_dir()]
            if hits:
                break
        if not hits:
            sys.exit(f"No {framework}.Ref {major}.x targeting pack found in {root / 'packs'} or {packages}: install a {major}.0 SDK "
                     f"(CI: dotnet-version '{major}.0.x' on actions/setup-dotnet) so the {tfm} reference assemblies can be resolved")
        found.append(max(hits, key=lambda hit: hit[0])[1])
    return found


def dependency_dirs(project_folder: str, tfm: str, packages: pathlib.Path | None = None):
    """Folders of the compile assemblies of the project's NuGet dependencies, from the restore result obj/project.assets.json."""
    assets = REPO / "src" / project_folder / "obj" / "project.assets.json"
    if not assets.exists():
        return []
    document = json.loads(assets.read_text(encoding="utf-8"))
    folders = [pathlib.Path(f) for f in document.get("packageFolders", {})] or [packages or nuget_packages()]
    dirs = []
    for key, entry in document.get("targets", {}).get(tfm, {}).items():
        if entry.get("type") != "package":
            continue
        package_id, version = key.split("/")
        for asset in entry.get("compile", {}):
            if asset.endswith(".dll"):
                for folder in folders:
                    candidate = (folder / package_id.lower() / version.lower() / asset).parent
                    if candidate.is_dir() and candidate not in dirs:
                        dirs.append(candidate)
                        break
    return dirs


def reference_args(side_dir: pathlib.Path, tfm: str, project_folder: str, siblings=()):
    """The comma-separated reference folders of one side: its own folder, the sibling packages it references (the baseline
    packages on the left), the shared framework and the package dependencies."""
    dirs = [side_dir, *siblings, *framework_reference_dirs(tfm), *dependency_dirs(project_folder, RIGHT_TFM)]
    return ",".join(str(d) for d in dirs)


UNRESOLVED = re.compile(r"^Could not resolve reference", re.M)


def unresolved_lines(output: str):
    """The 'Could not resolve reference ...' lines. They carry no CP code and the tool still exits 0 and says it ran successfully."""
    return [line for line in output.splitlines() if UNRESOLVED.match(line)]


def is_broken(returncode: int, output: str) -> bool:
    """The tool exits 0 even when it reports breaks, so the output is the verdict; unresolved references fail too (a verdict
    reached without every reference is not a verdict)."""
    return (returncode != 0 or "breaking changes found" in output or bool(re.search(r"^CP\d{4}:", output, re.M))
            or bool(unresolved_lines(output)))


def sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


DOWNLOAD_TIMEOUT_SECONDS = 60
DOWNLOAD_ATTEMPTS = 3


def download(url: str, dest: pathlib.Path, opener=urllib.request.urlopen, sleep=time.sleep) -> None:
    """Download url to dest. Each attempt has a 60 s socket timeout (connect and every read); 3 attempts with 2 s / 4 s backoff.

    A stalled transfer used to hang for hours because urlretrieve has no timeout. The file is written to a temporary name and
    renamed only when complete, so a failed attempt never leaves a partial package behind.
    """
    partial = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with opener(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
                data = response.read()
            partial.write_bytes(data)
            partial.replace(dest)
            return
        except (OSError, urllib.error.URLError) as error:  # socket.timeout and URLError are OSError subclasses
            last = error
            partial.unlink(missing_ok=True)
            if attempt < DOWNLOAD_ATTEMPTS:
                sleep(2 ** attempt)
    sys.exit(f"Could not download {url} after {DOWNLOAD_ATTEMPTS} attempts "
             f"({DOWNLOAD_TIMEOUT_SECONDS} s timeout each): {last}. Check the network or proxy and rerun.")


def fetch_local(package: str, baseline_dir: pathlib.Path) -> pathlib.Path:
    """Extract DIR/<package>.<BASELINE>.nupkg into a fresh folder (a locally built baseline is never cached or pinned)."""
    nupkg = baseline_dir / f"{package}.{BASELINE}.nupkg"
    if not nupkg.exists():
        sys.exit(f"{nupkg} not found: pack the v10 worktree first (dotnet pack TabTabGo.Storage.sln -c Release -o {baseline_dir})")
    dest = CACHE / "local" / package
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with zipfile.ZipFile(nupkg) as z:
        z.extractall(dest)
    return dest


def fetch(package: str, baseline_dir: pathlib.Path | None = None) -> pathlib.Path:
    if baseline_dir is not None:
        return fetch_local(package, baseline_dir)
    if package not in BASELINE_SHA256:
        sys.exit(f"No pinned SHA-256 for {package} {BASELINE}: record the published package hashes in BASELINE_SHA256 after 10.0.0 "
                 "is published, or pass --baseline-dir with packages built from the v10 worktree")
    dest = CACHE / package
    marker = dest / ".done"
    nupkg = CACHE / f"{package}.{BASELINE}.nupkg"
    expected = BASELINE_SHA256[package]
    if marker.exists() and (not nupkg.exists() or sha256(nupkg) != expected):
        sys.exit(f"{nupkg} does not match the pinned SHA-256; delete artifacts/apicompat-baseline and rerun")
    if not marker.exists():
        dest.mkdir(parents=True, exist_ok=True)
        url = f"https://api.nuget.org/v3-flatcontainer/{package.lower()}/{BASELINE}/{package.lower()}.{BASELINE}.nupkg"
        download(url, nupkg)
        if sha256(nupkg) != expected:
            sys.exit(f"{package} {BASELINE}: downloaded package does not match the pinned SHA-256 {expected}")
        with zipfile.ZipFile(nupkg) as z:
            z.extractall(dest)
        for f in dest.rglob("*"):
            f.chmod(0o755 if f.is_dir() else 0o644)
        marker.write_text("ok")
    return dest


def paths(package: str, folder: str, tfm: str, baseline_dir: pathlib.Path | None = None):
    asm = "TabTabGo.Storage.Azure" if package == "TabTabGo.Storage.Azure" else package
    left_dir = fetch(package, baseline_dir) / "lib" / tfm
    right_dir = REPO / "src" / folder / "bin" / "Release" / RIGHT_TFM
    if not (right_dir / f"{asm}.dll").exists():
        sys.exit(f"Build first: {right_dir / (asm + '.dll')} not found (dotnet build TabTabGo.Storage.sln -c Release)")
    return asm, left_dir, right_dir


def annotate(raw: str, package: str):
    """Add a '<!-- SBn: reason -->' comment before every suppression; returns (xml, unmapped targets)."""
    unmapped = []

    def rule_for(target: str):
        return EXACT.get(target)

    def repl(match):
        block = match.group(0)
        target = re.search(r"<Target>([^<]*)</Target>", block).group(1)
        found = rule_for(target)
        if found is None:
            unmapped.append(target)
            return block
        return f"<!-- {found[0]}: {found[1]} -->\n  {block}"

    # Left/Right hold machine-specific absolute paths; matching on DiagnosticId + Target is enough and portable.
    raw = re.sub(r"\s*<(Left|Right)>[^<]*</\1>", "", raw)
    return re.sub(r"<Suppression>.*?</Suppression>", repl, raw, flags=re.S), unmapped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true", help="regenerate compat/*.suppressions.xml")
    ap.add_argument("--baseline-dir", type=pathlib.Path, help="folder with locally packed v10 packages (<id>.10.0.0.nupkg)")
    args = ap.parse_args()
    COMPAT.mkdir(exist_ok=True)
    failed = False
    # The baseline packages reference each other (every one references TabTabGo.Storage), so all of them are left-side references.
    baseline_libs = [fetch(package, args.baseline_dir) / "lib" / tfm for package, _, tfm in PACKAGES]
    for package, folder, tfm in PACKAGES:
        asm, left, right = paths(package, folder, tfm, args.baseline_dir)
        suppressions = COMPAT / f"{asm}.suppressions.xml"
        common = ["--left-assembly", str(left / f"{asm}.dll"), "--right-assembly", str(right / f"{asm}.dll"),
                  "--left-assembly-references", reference_args(left, tfm, folder, baseline_libs),
                  "--right-assembly-references", reference_args(right, RIGHT_TFM, folder)]
        if args.update:
            raw_path = CACHE / f"{asm}.raw.xml"
            result = tool(*common, "--generate-suppression-file", "--suppression-file", str(raw_path))
            if result.returncode != 0 or unresolved_lines(result.stdout + result.stderr):
                # fail before a suppression file is written or deleted from an unreliable run
                sys.stderr.write(result.stdout + result.stderr)
                failed = True
                continue
            if raw_path.exists():
                xml, unmapped = annotate(raw_path.read_text(encoding="utf-8"), package)
                raw_path.unlink()
                if unmapped:
                    failed = True
                    print(f"{asm}: UNMAPPED breaks (add a RULES row citing the spec 6.4 id, or fix the API):")
                    for target in unmapped:
                        print("   ", target)
                suppressions.write_text(xml)
                print(f"{asm}: {xml.count('<Suppression>')} suppression(s) written")
            else:
                if suppressions.exists():
                    suppressions.unlink()
                print(f"{asm}: no breaks")
            continue

        extra = ["--suppression-file", str(suppressions)] if suppressions.exists() else []
        result = tool(*common, *extra)
        output = result.stdout + result.stderr
        broken = is_broken(result.returncode, output)
        sys.stdout.write(output[-2500:] if broken else f"{asm}: ok\n")
        if broken:
            failed = True
        elif suppressions.exists():
            text = suppressions.read_text(encoding="utf-8")
            blocks = text.count("<Suppression>")
            cited = len(re.findall(r"<!--\s*SB[\w-]*:", text))
            if blocks != cited:
                print(f"{asm}: {blocks - cited} suppression(s) do not cite a spec 6.4 row")
                failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
