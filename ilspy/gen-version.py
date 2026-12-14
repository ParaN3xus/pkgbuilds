#!/usr/bin/env python3
"""Generate ICSharpCode.Decompiler/Properties/DecompilerVersionInfo.cs and VERSION
the same way BuildTools/update-assemblyinfo.ps1 does, without needing pwsh."""
import re
import subprocess
import sys
from pathlib import Path

repo = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
template = repo / "ICSharpCode.Decompiler/Properties/DecompilerVersionInfo.template.cs"
ps1 = repo / "BuildTools/update-assemblyinfo.ps1"
out = repo / "ICSharpCode.Decompiler/Properties/DecompilerVersionInfo.cs"


def git(*args):
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                              text=True, check=True).stdout.strip()
    except Exception:
        return ""


script = ps1.read_text()
base_commit = re.search(r'\$baseCommit = "([0-9a-f]+)"', script).group(1)
base_rev = int(re.search(r'\$baseCommitRev = (\d+)', script).group(1))

tex = template.read_text()
major = re.search(r'Major = "(\w+)"', tex).group(1)
minor = re.search(r'Minor = "(\w+)"', tex).group(1)
build = re.search(r'Build = "(\w+)"', tex).group(1)
version_name = re.search(r'VersionName = (\w+)', tex).group(1)

count = git("rev-list", "--count", f"{base_commit}..HEAD")
revision = str(int(count) + base_rev) if count.isdigit() else "0"
commit_hash = git("rev-list", "--max-count", "1", "HEAD") or "0" * 40
short_hash = git("rev-parse", "--short=8", commit_hash) or "00000000"
# We build a tagged release, so no branch/release-name postfix is applied.
branch_postfix = ""
version_postfix = "" if version_name == "null" else f"-{version_name}"

full_version = f"{major}.{minor}.{build}.{revision}{branch_postfix}{version_postfix}"

text = tex.replace("$INSERTREVISION$", revision)
text = text.replace("$INSERTBRANCHPOSTFIX$", branch_postfix)
text = text.replace("$INSERTVERSIONNAMEPOSTFIX$", version_postfix)
text = text.replace("$INSERTSHORTCOMMITHASH$", short_hash)
text = text.replace("$INSERTCOMMITHASH$", commit_hash)
out.write_text(text.replace("\r\n", "\n").replace("\n", "\r\n"), encoding="utf-8", newline="")

(repo / "VERSION").write_text(full_version, encoding="utf-8")
print(f"version {full_version} (commit {short_hash})")
