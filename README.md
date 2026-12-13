# OpenPrograms Modern

The package index and website for [OPPM](https://github.com/OpenProgramsModern/Vexatos-Programs/tree/master/oppm), the OpenPrograms Package Manager, for OpenComputers: Overclocked. The site is at <https://openprogramsmodern.github.io/>.

## What's here

| Path | What it is |
|---|---|
| `repos.cfg` | The repositories packages come from. Add yours here. |
| `scripts/build.py` | Builds the index and the site. Python 3 standard library only. |
| `site/` | The web page: a package browser over `packages.json`. |
| `.github/workflows/pages.yml` | Builds and publishes to GitHub Pages on every push, every hour, and on demand. |

The published site serves:

| URL | Used by |
|---|---|
| `https://openprogramsmodern.github.io/packages.cfg` | OPPM: every package of every repository in one Lua table, with folder entries already expanded into files. |
| `https://openprogramsmodern.github.io/repos.cfg` | OPPM, if the index can't be loaded: it then asks each repository itself. |
| `https://openprogramsmodern.github.io/packages.json` | The web page and other tools: the same packages, plus each repository's status and any problems found. |

Expanding folders here means OPPM makes one request to list or install packages, and never calls the GitHub API,
which allows only 60 requests an hour per IP without a token. On a server, every player shares that IP.

## Adding your repository

1. Put a `programs.cfg` at the root of your GitHub repository (format below).
2. Open a pull request adding it to `repos.cfg`:

   ```lua
   ["Your-Programs"] = {
     repo = "you/Your-Programs",
     branch = "main",  -- optional: your default branch if left out
   },
   ```

3. Once merged, your packages show up within the hour. To update the index right away after you change your
   `programs.cfg`, ask a maintainer, or have your repository send a `repository_dispatch` event of type
   `programs-updated` to this one.

Check the build's summary (in the Actions tab) for problems with your packages: they're skipped with a warning,
they don't break the build.

## programs.cfg

A Lua table of packages by name. Names must be lower case, since OPPM lowercases what players type.

```lua
{
  ["print3d"] = {
    files = {
      ["master/print3d.lua"] = "/bin",                -- branch/path in your repository = where it's installed
      [":master/models/"] = "/share/models",          -- a leading ':' installs a whole folder (and its subfolders)
      ["master/print3d.cfg"] = "//etc",               -- '//' installs to an absolute path instead of under /usr
    },
    dependencies = {
      ["librt"] = "/",                                -- other packages, installed along with this one
      ["https://example.com/file.lua"] = "/lib",      -- or files from elsewhere, by URL
    },
    name = "Print3D",                                 -- shown by `oppm info` and on the website
    description = "Sends 3D model files to a 3D printer.",
    authors = "Sangar",
    note = "Also install print3d-examples.",
    hidden = false,                                   -- true: installable, but not listed
    repo = "tree/master/print3d.lua",                 -- the page the website's Source link opens
  },
}
```

Paths without `//` are relative to the install path, `/usr` by default, so `"/bin"` means `/usr/bin`.

## OPPM

OPPM itself is the `oppm` package in
[OpenProgramsModern/Vexatos-Programs](https://github.com/OpenProgramsModern/Vexatos-Programs/tree/master/oppm), which
the OpenComputers: Overclocked OPPM floppy installs with `oppm install oppm`. Compared to the original by Vexatos, it:

- reads the repository list and index from this site instead of OpenPrograms',
- loads the whole package index in one request, and only asks each repository (and the GitHub API, for folders)
  if the index can't be loaded, or for repositories registered with `oppm register`,
- supports a `branch` per repository, for repositories whose default branch isn't `master`
  (`oppm register owner/repo@branch` too),
- takes `index = "https://..."` in `/etc/oppm.cfg`, to use another index, and keeps that file when updating.

Files whose name starts with `?` (like `["?master/x.cfg"] = "//etc"`) are installed only if they don't exist, and
aren't removed by updates: use it for settings files.

## Building locally

```sh
python3 -m unittest discover -s scripts -p "test_*.py"
python3 scripts/build.py --out _site            # set GITHUB_TOKEN for higher API limits
python3 -m http.server -d _site                 # then open http://localhost:8000
```

## Publishing

In the repository's settings, under **Pages**, set the source to **GitHub Actions**. The workflow then publishes on
every push to `main`, every hour, and when run by hand.
