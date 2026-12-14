#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "nvchecker[pypi]>=2.20",
# ]
# ///
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import NamedTuple
import urllib.request

# AUR package name to upstream package name.
ENTRY_TO_UPSTREAM: dict[str, str] = {
    # "python-example": "example",
}
UPSTREAM_TO_ENTRY = {v: k for k, v in ENTRY_TO_UPSTREAM.items()}

logger = logging.getLogger(__name__)


class Package(NamedTuple):
    name: str
    version: str
    revision: str | None
    gitref: str | None


def run_nvchecker(entry: str | None = None) -> list[str]:
    """Run nvchecker for one entry, or for every entry in the config when None."""
    cmd = [sys.executable, "-m", "nvchecker", "--logger=json", "-c", "nvchecker.toml"]
    if entry is not None:
        cmd += ["--entry", ENTRY_TO_UPSTREAM.get(entry, entry)]

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        logger.warning("GITHUB_TOKEN is not set; GitHub API requests will be rate limited")
        result = subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE)  # noqa: S603
        return result.stdout.splitlines()

    # Passed via a 0600 keyfile rather than argv so the token never shows up in `ps`.
    with tempfile.NamedTemporaryFile(mode="w", suffix=".toml", delete_on_close=False) as f:
        f.write(f"[keys]\ngithub = {json.dumps(token)}\n")
        f.close()
        result = subprocess.run(  # noqa: S603
            [*cmd, "--keyfile", f.name], check=True, text=True, stdout=subprocess.PIPE
        )
    return result.stdout.splitlines()


def parse_nvchecker_output(lines: list[str]) -> tuple[list[Package], bool]:
    """Return the packages nvchecker resolved and whether any entry failed."""
    packages = []
    failed = False
    for line in lines:
        data = json.loads(line)
        name = UPSTREAM_TO_ENTRY.get(data["name"], data["name"])
        if "version" in data:
            packages.append(
                Package(
                    name=name,
                    version=data["version"],
                    revision=data.get("revision"),
                    gitref=data.get("rich_result", {}).get("gitref"),
                )
            )
        elif data.get("level") == "error" and data["event"] != "no-result":
            # nvchecker logs the failure itself and then a "no-result" line for the same entry.
            logger.error("nvchecker failed for '%s': %s", name, data.get("error") or data["event"])
            failed = True
    return packages, failed


def extract_git_url(content: str) -> str | None:
    match = re.search(r'["\'](?:[^"\']*::)?git\+([^#"\']+)', content)
    if not match:
        return None
    git_url = match.group(1)
    if "$url" in git_url:
        url_match = re.search(r'(?m)^url=["\']?([^"\'\n]+?)["\']?$', content)
        if not url_match:
            return None
        git_url = git_url.replace("${url}", url_match.group(1)).replace("$url", url_match.group(1))
    return git_url


def resolve_revision(git_url: str, gitref: str) -> str | None:
    """Resolve a ref to a commit sha, peeling annotated tags."""
    result = subprocess.run(  # noqa: S603
        ["git", "ls-remote", git_url, gitref, f"{gitref}^{{}}"],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    refs = {}
    for line in result.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        refs[ref] = sha
    return refs.get(f"{gitref}^{{}}") or refs.get(gitref)


WEMEET_AUR_PKGBUILD_URL = "https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h=wemeet-bin"


def regenerate_srcinfo(dir_path: Path, srcinfo_path: Path) -> None:
    with srcinfo_path.open(mode="w") as f:
        subprocess.run(["makepkg", "--printsrcinfo"], stdout=f, check=True, cwd=dir_path)  # noqa: S603


def pkgbuild_field(content: str, name: str) -> str:
    match = re.search(rf"(?m)^{re.escape(name)}=(.+)$", content)
    if not match:
        msg = f"{name} not found in PKGBUILD"
        raise RuntimeError(msg)
    return match.group(1).strip().strip("'\"")


def set_pkgbuild_field(content: str, name: str, value: str) -> str:
    updated, count = re.subn(rf"(?m)^{re.escape(name)}=.+$", f"{name}={value}", content)
    if count != 1:
        msg = f"expected exactly one {name}= line, found {count}"
        raise RuntimeError(msg)
    return updated


def process_wemeet_16k_page(
    package: Package,
    dir_path: Path,
    pkgbuild_path: Path,
    srcinfo_path: Path,
    content: str,
) -> None:
    """Follow the aarch64 build of AUR's wemeet-bin; local patches stay ours."""
    with urllib.request.urlopen(WEMEET_AUR_PKGBUILD_URL, timeout=60) as resp:
        aur = resp.read().decode()

    new_pkgver = pkgbuild_field(aur, "_pkgver_arm")
    arm_md5 = pkgbuild_field(aur, "_arm_md5")
    sums_match = re.search(r"(?m)^sha512sums_aarch64=\('([0-9a-f]+)'\)$", aur)
    if not sums_match:
        msg = "sha512sums_aarch64 not found in AUR wemeet-bin PKGBUILD"
        raise RuntimeError(msg)
    arm_sum = sums_match.group(1)

    current_pkgver = pkgbuild_field(content, "pkgver")
    if current_pkgver == new_pkgver:
        return

    updated = content
    updated = set_pkgbuild_field(updated, "pkgver", new_pkgver)
    updated = set_pkgbuild_field(updated, "_pkgver_arm", new_pkgver)
    updated = set_pkgbuild_field(updated, "_arm_md5", arm_md5)
    updated = set_pkgbuild_field(updated, "sha512sums_aarch64", f"('{arm_sum}')")
    updated = re.sub(r"(?m)^pkgrel=.+$", "pkgrel=1", updated)

    pkgbuild_path.write_text(updated)
    regenerate_srcinfo(dir_path, srcinfo_path)
    print(f"Bump {package.name} from {current_pkgver} to {new_pkgver}")


def process_commit_pinned(
    package: Package,
    dir_path: Path,
    pkgbuild_path: Path,
    srcinfo_path: Path,
    content: str,
) -> None:
    """Track the head commit of a branch (nvchecker git source, use_commit)."""
    new_commit = package.version
    if not re.fullmatch(r"[0-9a-f]{40}", new_commit):
        msg = f"expected a full commit hash for {package.name}, got {new_commit!r}"
        raise RuntimeError(msg)

    current_commit = pkgbuild_field(content, "_commit").strip("'\"")
    if current_commit == new_commit:
        return

    pkgver = pkgbuild_field(content, "pkgver")
    rel_match = re.search(r"(?m)^pkgrel=(\d+)\.(\d+)$", content)
    if not rel_match:
        msg = f"unexpected pkgrel format for {package.name}"
        raise RuntimeError(msg)
    old_rel = rel_match.group(0).split("=", 1)[1]
    new_rel = f"{int(rel_match.group(1)) + 1}.{rel_match.group(2)}"

    updated = set_pkgbuild_field(content, "_commit", new_commit)
    updated = re.sub(r"(?m)^pkgrel=.+$", f"pkgrel={new_rel}", updated)

    pkgbuild_path.write_text(updated)
    subprocess.run(["updpkgsums"], check=True, stdout=subprocess.DEVNULL, cwd=dir_path)  # noqa: S603
    regenerate_srcinfo(dir_path, srcinfo_path)
    print(f"Bump {package.name} from {pkgver}-{old_rel} to {pkgver}-{new_rel}")


PACKAGE_UPDATERS = {
    "wemeet-16k-page": process_wemeet_16k_page,
    "xwayland-satellite-pr452": process_commit_pinned,
}


def process_package(package: Package) -> None:
    dir_path = Path(package.name)
    pkgbuild_path = dir_path / "PKGBUILD"
    srcinfo_path = dir_path / ".SRCINFO"

    content = pkgbuild_path.read_text()
    if not content:
        msg = f"Failed to read PKGBUILD for package {package.name}"
        raise RuntimeError(msg)

    updater = PACKAGE_UPDATERS.get(package.name)
    if updater is not None:
        updater(package, dir_path, pkgbuild_path, srcinfo_path, content)
        return

    match = re.search(r"(?m)^pkgver=(.+)$", content)
    if not match:
        msg = f"pkgver not found in PKGBUILD for package {package.name}"
        raise RuntimeError(msg)

    current_version = match.group(1).strip()

    if current_version == package.version:
        return

    updated_content = re.sub(r"(?m)^pkgver=(.+)$", f"pkgver={package.version}", content)
    updated_content = re.sub(r"(?m)^pkgrel=(.+)$", "pkgrel=1", updated_content)

    if re.search(r"(?m)^_commit=", updated_content):
        # Prefer resolving the ref ourselves: nvchecker's revision is the tag
        # object id for annotated tags, not the commit it points to.
        revision = None
        if package.gitref:
            git_url = extract_git_url(updated_content)
            if git_url:
                revision = resolve_revision(git_url, package.gitref)
        revision = revision or package.revision
        if not revision:
            msg = f"Could not determine commit for {package.name} {package.version}"
            raise RuntimeError(msg)
        updated_content = re.sub(r"(?m)^_commit=(.+)$", f"_commit='{revision}'", updated_content)

    pkgbuild_path.write_text(updated_content)

    if "sums=('SKIP')" not in updated_content:
        # TODO: Hint to the user if this is uninstalled it's from the 'pacman-contrib' package.
        subprocess.run(["updpkgsums"], check=True, stdout=subprocess.DEVNULL, cwd=dir_path)

    regenerate_srcinfo(dir_path, srcinfo_path)

    print(f"Bump {package.name} from {current_version} to {package.version}")


def _directory(value: str) -> str:
    if not os.path.isdir(value):
        msg = f"'{value}' is not a valid directory path."
        raise argparse.ArgumentTypeError(msg)
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="Process package version updates")
    parser.add_argument(
        "packages",
        nargs="*",
        type=_directory,
        help="Packages to process (default: every entry in nvchecker.toml)",
    )
    args = parser.parse_args()

    if args.packages:
        packages, failed = [], False
        for entry in args.packages:
            found, entry_failed = parse_nvchecker_output(run_nvchecker(entry))
            packages += [p for p in found if p.name == entry]
            failed |= entry_failed
    else:
        packages, failed = parse_nvchecker_output(run_nvchecker())

    for package in packages:
        if not os.path.isdir(package.name):
            logger.warning("Skipping '%s': no such package directory", package.name)
            continue
        try:
            process_package(package)
        except (RuntimeError, subprocess.CalledProcessError):
            logger.exception("Failed to process '%s'", package.name)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
