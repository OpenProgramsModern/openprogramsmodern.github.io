// The package browser: lists packages.json, made by scripts/build.py.
"use strict";

const state = { packages: [], repositories: [], repo: null, query: "", showHidden: false };

const $ = (selector) => document.querySelector(selector);

function text(element, value) {
  element.textContent = value ?? "";
  element.hidden = !value;
}

// Where OPPM puts a file: paths starting with // are absolute, others are under the install path (/usr).
function destination(target) {
  return target.startsWith("//") ? target.slice(1) : "/usr" + (target.startsWith("/") ? "" : "/") + target;
}

function sourceUrl(pkg) {
  const base = `https://github.com/${pkg.repository}`;
  return pkg.repo ? `${base}/${pkg.repo.replace(/^\/+/, "")}` : base;
}

function fileUrl(pkg, source) {
  if (/^https?:\/\//i.test(source)) return source;
  const [branch, ...path] = source.replace(/^\?/, "").split("/");
  return `https://github.com/${pkg.repository}/blob/${branch}/${path.join("/")}`;
}

function matches(pkg) {
  if (pkg.hidden && !state.showHidden) return false;
  if (state.repo && pkg.repository !== state.repo) return false;
  if (!state.query) return true;
  const haystack = [pkg.id, pkg.name, pkg.description, pkg.authors, pkg.note].join(" ").toLowerCase();
  return state.query.split(/\s+/).every((word) => haystack.includes(word));
}

async function copy(button, value) {
  try {
    await navigator.clipboard.writeText(value);
    button.textContent = "Copied!";
  } catch {
    button.textContent = value;
  }
  setTimeout(() => (button.textContent = value), 1500);
}

function renderPackage(pkg) {
  const node = $("#package-template").content.firstElementChild.cloneNode(true);
  node.id = `package-${pkg.id}`;
  node.querySelector(".package-name").textContent = pkg.name || pkg.id;
  node.querySelector(".package-id").textContent = pkg.id;
  text(node.querySelector(".package-description"), pkg.description);
  text(node.querySelector(".package-note"), pkg.note);
  if (pkg.hidden) node.classList.add("hidden-package");

  const meta = node.querySelector(".package-meta");
  const addMeta = (label, value) => {
    if (!value) return;
    const dt = document.createElement("dt");
    dt.textContent = label;
    const dd = document.createElement("dd");
    if (value instanceof Node) dd.append(value); else dd.textContent = value;
    meta.append(dt, dd);
  };
  addMeta("Authors", pkg.authors);
  const dependencies = Object.keys(pkg.dependencies || {});
  if (dependencies.length) {
    const list = document.createDocumentFragment();
    dependencies.forEach((dep, i) => {
      if (i) list.append(", ");
      if (/^https?:\/\//i.test(dep)) {
        list.append(dep);
      } else {
        const link = document.createElement("a");
        link.href = `#package-${dep}`;
        link.textContent = dep;
        link.addEventListener("click", () => setQuery(""));
        list.append(link);
      }
    });
    addMeta("Needs", list);
  }
  addMeta("Repository", pkg.repository);

  const command = `oppm install ${pkg.id}`;
  const button = node.querySelector(".copy");
  button.textContent = command;
  button.title = "Copy the install command";
  button.addEventListener("click", () => copy(button, command));

  const source = node.querySelector(".source");
  source.href = sourceUrl(pkg);

  const files = Object.entries(pkg.files || {}).sort(([a], [b]) => a.localeCompare(b));
  const toggle = node.querySelector(".files-toggle");
  const table = node.querySelector(".files");
  toggle.textContent = `${files.length} file${files.length === 1 ? "" : "s"}`;
  toggle.addEventListener("click", () => {
    const open = table.hidden;
    table.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (open && !table.tBodies[0].rows.length) {
      for (const [from, to] of files) {
        const row = table.tBodies[0].insertRow();
        const link = document.createElement("a");
        link.href = fileUrl(pkg, from);
        link.textContent = from.replace(/^\??[^/]+\//, "");
        row.insertCell().append(link);
        row.insertCell().textContent = destination(to) + (from.startsWith("?") ? " (kept if it exists)" : "");
      }
    }
  });
  return node;
}

function render() {
  const visible = state.packages.filter(matches);
  const list = $("#packages");
  list.replaceChildren(...visible.map(renderPackage));
  const total = state.packages.filter((p) => !p.hidden || state.showHidden).length;
  $("#status").textContent = visible.length === total
    ? `${total} packages`
    : `${visible.length} of ${total} packages`;
  document.querySelectorAll("#repos button").forEach((chip) => {
    chip.setAttribute("aria-pressed", String((chip.dataset.repo || null) === state.repo));
  });
}

function setQuery(value) {
  state.query = value.trim().toLowerCase();
  $("#search").value = value;
  const url = new URL(location.href);
  if (state.query) url.searchParams.set("q", value.trim()); else url.searchParams.delete("q");
  history.replaceState(null, "", url);
  render();
}

function renderRepositories(generated) {
  const chips = $("#repos");
  const all = document.createElement("button");
  all.type = "button";
  all.textContent = "All";
  all.addEventListener("click", () => { state.repo = null; render(); });
  chips.append(all);
  for (const repo of state.repositories.filter((r) => r.packages)) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.dataset.repo = repo.repo;
    chip.textContent = repo.name;
    chip.addEventListener("click", () => { state.repo = repo.repo; render(); });
    chips.append(chip);
  }

  const rows = $("#repo-table");
  for (const repo of state.repositories) {
    const row = rows.insertRow();
    const link = document.createElement("a");
    link.href = `https://github.com/${repo.repo || ""}`;
    link.textContent = repo.repo || repo.name;
    row.insertCell().append(link);
    row.insertCell().textContent = repo.branch || "";
    row.insertCell().textContent = repo.packages ?? "";
    const status = row.insertCell();
    status.textContent = repo.error || "OK";
    status.className = repo.error ? "bad" : "good";
  }
  if (generated) {
    $("#generated").textContent = `Index built ${new Date(generated).toLocaleString()}.`;
  }
}

async function main() {
  try {
    const response = await fetch("packages.json", { cache: "no-cache" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const index = await response.json();
    state.packages = index.packages;
    state.repositories = index.repositories;
    renderRepositories(index.generated);
  } catch (error) {
    $("#status").textContent = `Couldn't load the package list (${error.message}).`;
    return;
  }
  $("#search").addEventListener("input", (e) => setQuery(e.target.value));
  $("#show-hidden").addEventListener("change", (e) => { state.showHidden = e.target.checked; render(); });
  const query = new URL(location.href).searchParams.get("q");
  if (query) setQuery(query); else render();
  if (location.hash) document.querySelector(location.hash)?.scrollIntoView();
}

main();
