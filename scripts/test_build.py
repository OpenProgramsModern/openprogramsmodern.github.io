"""Tests for the Lua data reader/writer and the index build, with a fake GitHub."""

import math
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import luadata  # noqa: E402


class LuaDataTest(unittest.TestCase):

    def test_reads_programs_cfg_syntax(self):
        value = luadata.loads('''
            -- a comment
            {
              ["print3d"] = {
                files = { ["master/print3d.lua"] = "/bin", [":master/models/"] = "/share/models" },
                name = 'Print3D', --[[ long
                comment ]] hidden = false,
                note = [[line one
            line two]],
                tint = 0x48B518, scale = -1.5, count = 3;
                list = { "a", "b", nil, "c" },
                escaped = "tab\\tquote\\"newline\\n\\65",
              },
            }''')
        package = value["print3d"]
        self.assertEqual(package["files"][":master/models/"], "/share/models")
        self.assertEqual(package["name"], "Print3D")
        self.assertFalse(package["hidden"])
        self.assertEqual(package["note"], "line one\n            line two")
        self.assertEqual(package["tint"], 0x48B518)
        self.assertEqual(package["scale"], -1.5)
        self.assertEqual(package["count"], 3)
        self.assertEqual(package["list"], {1: "a", 2: "b", 4: "c"})
        self.assertEqual(package["escaped"], 'tab\tquote"newline\nA')

    def test_rejects_code(self):
        with self.assertRaises(luadata.LuaError):
            luadata.loads("{ x = os.execute('rm') }")
        with self.assertRaises(luadata.LuaError):
            luadata.loads("{ x = 1 } extra")

    def test_written_data_reads_back(self):
        value = {"oppm": {"files": {"main/oppm/oppm.lua": "/bin"}, "hidden": True, "n": 2, "f": 0.5,
                          "big": math.inf, "text": 'a "quoted"\nline\x01', "end": "keyword"}}
        for indent in (None, 1):
            self.assertEqual(luadata.loads(luadata.dumps(value, indent)), value)
        self.assertIn('["end"]=', luadata.dumps({"end": 1}), "keywords need brackets")


class FakeFetcher:

    def __init__(self, files, trees, default_branches=None):
        self.files = files
        self.trees = trees
        self.default_branches = default_branches or {}
        self.api_calls = 0

    def get(self, url, api=False):
        if url not in self.files:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        return self.files[url]

    def json(self, url):
        self.api_calls += 1
        for (repo, branch), paths in self.trees.items():
            if url.startswith(f"https://api.github.com/repos/{repo}/git/trees/{branch}?"):
                return {"tree": [{"path": p, "type": "blob"} for p in paths]}
        for repo, branch in self.default_branches.items():
            if url == f"https://api.github.com/repos/{repo}":
                return {"default_branch": branch}
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)


class BuildTest(unittest.TestCase):

    def run_build(self, programs, tree, repos=None):
        fetcher = FakeFetcher(
            {"https://raw.githubusercontent.com/me/progs/master/programs.cfg": programs},
            {("me/progs", "master"): tree})
        b = build.Build(fetcher)
        packages, statuses = b.run(repos or '{ ["Mine"] = { repo = "me/progs", branch = "master" } }')
        return packages, statuses, b.warnings, fetcher

    def test_folders_expand_like_oppm(self):
        packages, statuses, warnings, fetcher = self.run_build('''{
            ["models"] = { files = {
                [":master/models/"] = "/share/models",
                [":master/abs"] = "//etc/thing",
                ["master/main.lua"] = "/bin",
                ["?master/settings.cfg"] = "//etc" } } }''',
            ["main.lua", "settings.cfg", "models/a.3dm", "models/sub/b.3dm", "modelsnot/c.3dm", "abs/x.cfg"])
        self.assertEqual(packages["models"]["files"], {
            "master/models/a.3dm": "/share/models",
            "master/models/sub/b.3dm": "/share/models/sub",
            "master/abs/x.cfg": "//etc/thing",
            "master/main.lua": "/bin",
            "?master/settings.cfg": "//etc",
        })
        self.assertEqual(packages["models"]["repository"], "me/progs")
        self.assertEqual(statuses, [{"name": "Mine", "repo": "me/progs", "branch": "master", "packages": 1}])
        self.assertEqual(warnings, [])
        self.assertEqual(fetcher.api_calls, 1, "one tree request per branch")

    def test_problems_are_warnings_not_failures(self):
        packages, _, warnings, _ = self.run_build('''{
            ["ok"] = { files = { ["master/missing.lua"] = "/bin" } },
            ["Upper"] = { files = { ["master/a.lua"] = "/bin" } },
            ["nofiles"] = { name = "Nothing" },
            ["meta"] = { files = {}, dependencies = { ["ok"] = "/" }, version = "1.0", ["mpt-move"] = true },
            ["listdeps"] = { files = { ["master/a.lua"] = "/bin" }, dependencies = { "ok", ["meta"] = "/lib" } },
            ["badtype"] = { files = { ["master/a.lua"] = "/bin" }, hidden = "yes" } }''', ["a.lua"])
        self.assertEqual(set(packages), {"ok", "meta", "listdeps"},
                         "a missing file is only a warning; metapackages are fine")
        self.assertEqual(packages["listdeps"]["dependencies"], {"ok": "/", "meta": "/lib"})
        messages = " ".join(w["message"] for w in warnings)
        self.assertIn("doesn't exist", messages)
        self.assertIn("lower case", messages)
        self.assertIn("no files or dependencies", messages)
        self.assertNotIn("unknown field", messages, "mpt's fields are known")
        self.assertIn("should be a bool", messages)

    def test_missing_repositories_are_reported(self):
        _, statuses, _, _ = self.run_build("{}", [], repos='''{
            ["Mine"] = { repo = "me/progs", branch = "master" },
            ["Gone"] = { repo = "me/gone", branch = "main" },
            ["Broken"] = { } }''')
        by_name = {s["name"]: s for s in statuses}
        self.assertIn("404", by_name["Gone"]["error"])
        self.assertEqual(by_name["Broken"]["error"], "missing repo")
        self.assertEqual(by_name["Mine"]["packages"], 0)

    def test_first_repository_by_name_wins_a_clash(self):
        fetcher = FakeFetcher({
            "https://raw.githubusercontent.com/a/one/main/programs.cfg": '{ ["x"] = { files = { ["main/x.lua"] = "/bin" } } }',
            "https://raw.githubusercontent.com/b/two/main/programs.cfg": '{ ["x"] = { files = { ["main/x.lua"] = "/bin" } } }',
        }, {("a/one", "main"): ["x.lua"], ("b/two", "main"): ["x.lua"]}, {"a/one": "main", "b/two": "main"})
        b = build.Build(fetcher)
        packages, _ = b.run('{ ["B"] = { repo = "b/two" }, ["A"] = { repo = "a/one" } }')
        self.assertEqual(packages["x"]["repository"], "a/one")
        self.assertEqual(packages["x"]["branch"], "main", "default branch looked up")
        self.assertTrue(any("wins" in w["message"] for w in b.warnings))


if __name__ == "__main__":
    unittest.main()
