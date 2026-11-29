#!/usr/bin/env python3
"""Builds the OpenPrograms Modern site: the package index OPPM reads, and the web page listing packages.

Reads repos.cfg, fetches each repository's programs.cfg, and writes to the output folder (default _site):

  repos.cfg       the repository list, as is (OPPM falls back to it, and other tools read it)
  packages.cfg    every package of every repository, as one Lua table OPPM loads in a single request. Folder
                  entries (":branch/folder/") are already expanded into their files, so OPPM doesn't need the
                  GitHub API, which only allows 60 requests an hour per IP without a token.
  packages.json   the same, for the web page and other tools, with each repository's status
  index.html ...  the web page, from site/

Only the Python standard library is used. Set GITHUB_TOKEN for higher API limits (GitHub Actions does).
"""

import argparse
import json
import os
import posixpath
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import luadata  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = "openprograms-modern-index"

# Fields of a package in programs.cfg, and their types. Others are kept, with a warning.
PACKAGE_FIELDS = {
    "files": dict, "dependencies": dict, "name": str, "description": str, "authors": str, "note": str,
    "hidden": bool, "repo": str,
    # Used by Plan9k's package manager, mpt.
    "version": str, "mpt-move": bool,
}


class Fetcher:
    """GETs from GitHub, retrying briefly, with the token if there is one."""

    def __init__(self, token=None):
        self.token = token

    def get(self, url, api=False):
        headers = {"User-Agent": USER_AGENT}
        if api:
            headers["Accept"] = "application/vnd.github+json"
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
        last = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
                    return response.read().decode("utf-8")
            except urllib.error.HTTPError as e:
                if e.code in (404, 410):
                    raise
                last = e
            except (urllib.error.URLError, TimeoutError) as e:
                last = e
            time.sleep(2 ** attempt)
        raise last

    def json(self, url):
        return json.loads(self.get(url, api=True))


class Build:
    def __init__(self, fetcher):
        self.fetcher = fetcher
        self.warnings = []
        self.trees = {}

    def warn(self, where, message):
        self.warnings.append({"where": where, "message": message})
        print(f"warning: {where}: {message}", file=sys.stderr)

    def default_branch(self, repo):
        return self.fetcher.json(f"https://api.github.com/repos/{repo}")["default_branch"]

    def tree(self, repo, branch):
        """All file paths in a branch of a repository, from one API call."""
        key = (repo, branch)
        if key not in self.trees:
            ref = urllib.parse.quote(branch, safe="")
            data = self.fetcher.json(f"https://api.github.com/repos/{repo}/git/trees/{ref}?recursive=1")
            if data.get("truncated"):
                self.warn(repo, f"the file list of {branch} is too long for GitHub's API and was cut short")
            self.trees[key] = {item["path"] for item in data.get("tree", []) if item.get("type") == "blob"}
        return self.trees[key]

    # ------------------------------------------------------------------ #

    def expand_files(self, where, repo, files):
        """The files table with folder entries replaced by their files, as OPPM itself would."""
        result = {}
        for source, target in files.items():
            if not isinstance(source, str) or not isinstance(target, str):
                self.warn(where, f"file entry {source!r} = {target!r} isn't two strings, skipped")
                continue
            if source.lower().startswith(("http://", "https://")):
                result[source] = target
                continue
            if not source.startswith(":"):
                # '?' files are only installed if missing.
                branch, _, path = source.lstrip("?").partition("/")
                try:
                    if path not in self.tree(repo, branch):
                        self.warn(where, f"file {source} doesn't exist")
                except urllib.error.HTTPError:
                    self.warn(where, f"branch {branch} doesn't exist")
                result[source] = target
                continue
            branch, _, folder = source[1:].partition("/")
            folder = folder.strip("/")
            try:
                paths = self.tree(repo, branch)
            except urllib.error.HTTPError:
                self.warn(where, f"branch {branch} of folder entry {source} doesn't exist")
                continue
            absolute = target.startswith("//")
            base = target[1:] if absolute else target
            found = False
            for path in sorted(paths):
                if not path.startswith(folder + "/"):
                    continue
                found = True
                subfolder = posixpath.dirname(path[len(folder) + 1:])
                destination = posixpath.join(base, subfolder) if subfolder else base
                destination = destination.rstrip("/") or "/"
                result[f"{branch}/{path}"] = "/" + destination if absolute else destination
            if not found:
                self.warn(where, f"folder {folder} in {branch} is empty or doesn't exist")
        return result

    def package(self, where, repo, branch, name, info):
        if not isinstance(info, dict):
            self.warn(where, "isn't a table, skipped")
            return None
        for field, value in info.items():
            expected = PACKAGE_FIELDS.get(field)
            if expected is None:
                self.warn(where, f"unknown field '{field}', kept")
            elif not isinstance(value, expected):
                self.warn(where, f"field '{field}' should be a {expected.__name__}, skipped")
                return None
        if not info.get("files") and not info.get("dependencies"):
            self.warn(where, "has no files or dependencies, skipped")
            return None
        package = dict(info)
        dependencies = info.get("dependencies") or {}
        if any(isinstance(key, int) for key in dependencies):
            # {"lib"} instead of {["lib"] = "/"}: OPPM reads the keys, so it would look for a package named 1.
            self.warn(where, "dependencies should be [\"name\"] = \"/\" pairs, fixed in the index")
            package["dependencies"] = {(value if isinstance(key, int) else key): ("/" if isinstance(key, int) else value)
                                       for key, value in dependencies.items()}
        # Metapackages are only dependencies.
        package["files"] = self.expand_files(where, repo, info.get("files") or {})
        package["repository"] = repo
        package["branch"] = branch
        return package

    def run(self, repos_text):
        repos = luadata.loads(repos_text)
        if not isinstance(repos, dict):
            raise luadata.LuaError("repos.cfg isn't a table")
        packages = {}
        statuses = []
        # Repositories in name order, so which one wins a name clash doesn't change between builds.
        for key in sorted(repos, key=str):
            entry = repos[key]
            status = {"name": str(key)}
            statuses.append(status)
            if not isinstance(entry, dict) or not isinstance(entry.get("repo"), str):
                self.warn(f"repos.cfg [{key}]", "needs repo = \"owner/name\"")
                status["error"] = "missing repo"
                continue
            repo = entry["repo"]
            status["repo"] = repo
            try:
                branch = entry.get("branch") or self.default_branch(repo)
                status["branch"] = branch
                text = self.fetcher.get(f"https://raw.githubusercontent.com/{repo}/{branch}/programs.cfg")
                programs = luadata.loads(text)
                if not isinstance(programs, dict):
                    raise luadata.LuaError("programs.cfg isn't a table")
            except urllib.error.HTTPError as e:
                self.warn(repo, f"couldn't get programs.cfg ({e.code})")
                status["error"] = f"programs.cfg not found ({e.code})"
                continue
            except (urllib.error.URLError, TimeoutError) as e:
                self.warn(repo, f"couldn't reach GitHub: {e}")
                status["error"] = "unreachable"
                continue
            except luadata.LuaError as e:
                self.warn(f"{repo} programs.cfg", str(e))
                status["error"] = f"programs.cfg is invalid: {e}"
                continue
            count = 0
            for name in sorted(programs, key=str):
                if not isinstance(name, str):
                    self.warn(f"{repo} programs.cfg", f"package key {name!r} isn't a string, skipped")
                    continue
                where = f"{repo} package {name}"
                if name != name.lower():
                    # OPPM lowercases what's typed, so these can never be installed.
                    self.warn(where, "names must be lower case for OPPM to find them, skipped")
                    continue
                if name in packages:
                    self.warn(where, f"also in {packages[name]['repository']}, which wins")
                    continue
                package = self.package(where, repo, branch, name, programs[name])
                if package is not None:
                    packages[name] = package
                    count += 1
            status["packages"] = count
        return packages, statuses


def write(out, repos_text, packages, statuses, warnings):
    out.mkdir(parents=True, exist_ok=True)
    site = ROOT / "site"
    for item in site.iterdir():
        target = out / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)
    (out / ".nojekyll").write_text("")
    (out / "repos.cfg").write_text(repos_text, encoding="utf-8")
    (out / "packages.cfg").write_text(luadata.dumps(packages, indent=1) + "\n", encoding="utf-8")
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    index = {
        "generated": generated,
        "repositories": statuses,
        "packages": [dict(package, id=name) for name, package in sorted(packages.items())],
        "warnings": warnings,
    }
    (out / "packages.json").write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def summary(packages, statuses, warnings):
    lines = [f"## Package index", "", f"{len(packages)} packages from {len(statuses)} repositories.", "",
             "| Repository | Branch | Packages | Problem |", "|---|---|---|---|"]
    for status in statuses:
        lines.append(f"| {status.get('repo', status['name'])} | {status.get('branch', '')} | "
                     f"{status.get('packages', '')} | {status.get('error', '')} |")
    if warnings:
        lines += ["", "### Warnings", ""] + [f"- **{w['where']}**: {w['message']}" for w in warnings]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repos", default=str(ROOT / "repos.cfg"), help="the repository list (repos.cfg)")
    parser.add_argument("--out", default=str(ROOT / "_site"), help="where to write the site")
    parser.add_argument("--strict", action="store_true", help="fail on warnings")
    args = parser.parse_args()

    repos_text = Path(args.repos).read_text(encoding="utf-8")
    build = Build(Fetcher(os.environ.get("GITHUB_TOKEN")))
    try:
        packages, statuses = build.run(repos_text)
    except luadata.LuaError as e:
        print(f"error: repos.cfg: {e}", file=sys.stderr)
        return 1
    write(Path(args.out), repos_text, packages, statuses, build.warnings)
    report = summary(packages, statuses, build.warnings)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(report)
    return 1 if args.strict and build.warnings else 0


if __name__ == "__main__":
    sys.exit(main())
