"""Coleta: baixa os repositórios do inventário e grava data/manifest.json.

Uso (a partir da raiz do projeto):
    python -m pipeline.collect                 # todos os projetos
    python -m pipeline.collect --only hidroaccess static-nat-p4
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "rag-data" / "inventory.yaml"
PROJECTS_DIR = ROOT / "rag-data" / "projects"
REPOS_DIR = ROOT / "data" / "repos"
MANIFEST = ROOT / "data" / "manifest.json"

GITHUB_URL = "https://github.com/{repo}.git"
GIT_TIMEOUT_S = 300

# Nunca deixa o git abrir um prompt de usuário/senha (repo privado ou inexistente):
# ele falha na hora em vez de travar o script.
GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}


def load_inventory() -> list[dict]:
    """Lê o inventory.yaml e devolve a lista de projetos."""
    with INVENTORY.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data.get("projects", [])


def load_previous_manifest() -> dict[str, dict]:
    """Manifest da execução anterior, indexado por slug (vazio se não existir)."""
    if not MANIFEST.exists():
        return {}
    with MANIFEST.open(encoding="utf-8") as f:
        entries = json.load(f).get("projects", [])
    return {e["slug"]: e for e in entries}


def repo_list(project: dict) -> list[str]:
    """Normaliza 'repo' ou 'repos' para sempre devolver uma lista."""
    if project.get("repos"):
        return list(project["repos"])
    if project.get("repo"):
        return [project["repo"]]
    return []


# ---------------------------------------------------------------- git

def git(*args: str, cwd: Path | None = None) -> str:
    """Roda um comando git e devolve o stdout sem espaços nas pontas."""
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=GIT_ENV,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=GIT_TIMEOUT_S,
    )
    return result.stdout.strip()


def sync_repo(repo: str, dest: Path) -> str:
    """Clona ou atualiza um repo em dest. Devolve o hash do commit."""
    if (dest / ".git").exists():
        # fetch + reset em vez de pull: num clone raso o pull pode
        # reclamar de histórico divergente; o reset sempre deixa igual ao remoto.
        git("fetch", "--depth", "1", "origin", cwd=dest)
        git("reset", "--hard", "@{u}", cwd=dest)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "--depth", "1", GITHUB_URL.format(repo=repo), str(dest))
    return git("rev-parse", "HEAD", cwd=dest)


def git_error_message(exc: Exception) -> str:
    if isinstance(exc, subprocess.CalledProcessError):
        return (exc.stderr or str(exc)).strip().splitlines()[-1]
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"timeout após {GIT_TIMEOUT_S}s"
    return str(exc)


# ---------------------------------------------------------------- por tipo de fonte

def collect_github(project: dict) -> dict:
    slug = project["slug"]
    repos = repo_list(project)
    if not repos:
        return {"status": "error", "error": "source github sem 'repo' nem 'repos'", "checkouts": []}

    checkouts, errors = [], []
    for repo in repos:
        # Um repo: data/repos/<slug>/. Vários: data/repos/<slug>/<nome-do-repo>/.
        dest = REPOS_DIR / slug if len(repos) == 1 else REPOS_DIR / slug / repo.split("/")[-1]
        try:
            commit = sync_repo(repo, dest)
            checkouts.append({"repo": repo, "path": dest.relative_to(ROOT).as_posix(), "commit": commit})
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            errors.append(f"{repo}: {git_error_message(exc)}")

    entry = {"status": "ok" if not errors else "error", "checkouts": checkouts}
    if errors:
        entry["error"] = "; ".join(errors)
    return entry


def collect_local(project: dict) -> dict:
    code_dir = PROJECTS_DIR / project["slug"] / "code"
    has_files = code_dir.is_dir() and any(p.name != ".gitkeep" for p in code_dir.iterdir())
    if not has_files:
        return {"status": "warning", "warning": f"{code_dir.relative_to(ROOT).as_posix()} vazio ou inexistente", "checkouts": []}
    return {"status": "ok", "checkouts": [{"repo": None, "path": code_dir.relative_to(ROOT).as_posix(), "commit": None}]}


def collect_none(project: dict) -> dict:
    return {"status": "ok", "checkouts": []}


COLLECTORS = {"github": collect_github, "local": collect_local, "none": collect_none}


def collect_project(project: dict, previous: dict | None) -> dict:
    source = project.get("source")
    collector = COLLECTORS.get(source)
    if collector is None:
        result = {"status": "warning", "warning": f"source desconhecido: {source!r}", "checkouts": []}
    else:
        result = collector(project)

    old_commits = [c.get("commit") for c in (previous or {}).get("checkouts", [])]
    new_commits = [c.get("commit") for c in result["checkouts"]]
    # Projetos 'local' não têm commit: sempre marcados como alterados (a extração decide).
    changed = previous is None or new_commits != old_commits or None in new_commits

    return {"slug": project["slug"], "source": source, **result, "changed": changed}


# ---------------------------------------------------------------- main

def write_manifest(entries: list[dict]) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "projects": entries,
    }
    tmp = MANIFEST.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    tmp.replace(MANIFEST)  # troca atômica: nunca deixa um manifest pela metade


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="+", metavar="SLUG")
    args = parser.parse_args()

    projects = load_inventory()
    previous = load_previous_manifest()

    if args.only:
        unknown = set(args.only) - {p["slug"] for p in projects}
        if unknown:
            parser.error(f"slug(s) fora do inventário: {', '.join(sorted(unknown))}")
        targets = [p for p in projects if p["slug"] in args.only]
    else:
        targets = projects

    # Começa do manifest antigo para que --only não apague os outros projetos.
    results = dict(previous)
    for i, project in enumerate(targets, 1):
        slug = project["slug"]
        print(f"[{i}/{len(targets)}] {slug} ...", end=" ", flush=True)
        entry = collect_project(project, previous.get(slug))
        results[slug] = entry
        detail = entry.get("error") or entry.get("warning") or ("alterado" if entry["changed"] else "sem mudança")
        print(f"{entry['status']} ({detail})")

    # Mantém a ordem do inventário e descarta projetos que saíram dele.
    ordered = [results[p["slug"]] for p in projects if p["slug"] in results]
    write_manifest(ordered)

    counts = {s: sum(e["status"] == s for e in ordered) for s in ("ok", "warning", "error")}
    print(f"\nmanifest: {MANIFEST.relative_to(ROOT).as_posix()} | "
          f"ok={counts['ok']} warning={counts['warning']} error={counts['error']}")


if __name__ == "__main__":
    main()
