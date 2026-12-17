"""Extração: transforma repositórios e rag-data/ em data/documents.jsonl.

Uma linha por arquivo, já com texto limpo e metadados de origem.
Os arquivos descartados (e o motivo) vão para data/extract_skipped.jsonl.

Uso (a partir da raiz do projeto):
    python -m pipeline.extract
    python -m pipeline.extract --only hidroaccess
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RAG_DATA = ROOT / "rag-data"
INVENTORY = RAG_DATA / "inventory.yaml"
PROFILE_DIR = RAG_DATA / "profile"
PROJECTS_DIR = RAG_DATA / "projects"
DATA = ROOT / "data"
MANIFEST = DATA / "manifest.json"
DOCUMENTS = DATA / "documents.jsonl"
SKIPPED = DATA / "extract_skipped.jsonl"

MAX_BYTES = 200_000            # arquivo de texto maior que isso quase sempre é dado, não código
MAX_NOTEBOOK_BYTES = 5_000_000  # notebooks são grandes por causa das saídas, que serão removidas

# ---------------------------------------------------------------- regras de exclusão

SKIP_DIRS = {
    "node_modules", "venv", "env", "__pycache__", "site-packages", "dist", "build",
    "target", "out", "bin", "obj", "coverage", "htmlcov", "vendor", "migrations",
    "data", "dataset", "datasets", "logs", "tmp",
}
# Pastas que começam com "." (.git, .venv, .idea, .vscode...) também são puladas.

SKIP_FILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
    "Cargo.lock", "composer.lock", "Gemfile.lock", "uv.lock", ".DS_Store", "Thumbs.db",
    # boilerplate gerado por ferramentas: ruído na busca, não diz nada sobre o projeto
    "gradlew", "gradlew.bat", "mvnw", "mvnw.cmd", "gradle-wrapper.properties",
}
BOILERPLATE_PREFIXES = ("license", "licence", "copying")  # texto de licença padrão

SKIP_EXTENSIONS = {
    # imagens, mídia, fontes
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg", ".webp", ".tif", ".tiff",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".webm", ".ttf", ".otf", ".woff", ".woff2", ".eot",
    # documentos e compactados
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".odt", ".zip", ".tar",
    ".gz", ".rar", ".7z",
    # dados e modelos
    ".csv", ".tsv", ".parquet", ".feather", ".h5", ".hdf5", ".pkl", ".pickle", ".joblib",
    ".npy", ".npz", ".pt", ".pth", ".onnx", ".ckpt", ".safetensors", ".db", ".sqlite",
    ".sqlite3", ".mat", ".nc", ".shp", ".dbf", ".shx", ".tif", ".pcap", ".log",
    # binários e gerados
    ".exe", ".dll", ".so", ".dylib", ".o", ".a", ".class", ".jar", ".pyc", ".pyd",
    ".wasm", ".map", ".min.js", ".min.css", ".bin", ".dat",
    # segredos
    ".pem", ".key", ".p12", ".pfx", ".crt", ".cer",
    # arquivos de design/diagrama (binários)
    ".psd", ".ai", ".fig", ".sketch", ".xcf", ".asta", ".vsdx", ".drawio.png",
}

SECRET_FILE_NAMES = re.compile(
    r"^(\.env(\..*)?|id_rsa.*|id_ed25519.*|credentials?.*|credenciais.*|senhas?\..*|passwords?\..*|.*secret.*\.json)$",
    re.I,
)

# Chave privada inteira: o arquivo é descartado.
PRIVATE_KEY = re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")

# Segredos dentro do código: o valor é trocado por [REMOVIDO] e o arquivo continua.
# Assim o RAG ainda consegue explicar o código, mas nunca repete a chave.
REDACTED = "[REMOVIDO]"
SECRET_TOKENS = [
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                       # chave AWS
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),             # token GitHub
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),                  # chaves estilo OpenAI/Anthropic
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),                  # chave Google
]
# Atribuição com valor literal: SECRET_KEY = '...', password: "...". Só o valor é trocado.
SECRET_ASSIGNMENT = re.compile(
    r"""(?i)(\b(?:api[_-]?key|secret[_-]?key|secret|password|passwd|token)\b\s*[:=]\s*)(['"])([^'"\s]{12,})\2"""
)

# ---------------------------------------------------------------- classificação

LANGS = {
    ".py": "python", ".ipynb": "python", ".js": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".html": "html", ".css": "css", ".scss": "css",
    ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp", ".cc": "cpp", ".java": "java",
    ".kt": "kotlin", ".go": "go", ".rs": "rust", ".rb": "ruby", ".php": "php", ".cs": "csharp",
    ".hs": "haskell", ".pl": "prolog", ".lua": "lua", ".r": "r", ".sql": "sql",
    ".sh": "shell", ".bash": "shell", ".ps1": "powershell", ".bat": "batch",
    ".p4": "p4", ".ino": "arduino", ".m": "matlab", ".jl": "julia", ".scala": "scala",
    ".md": "markdown", ".rst": "rst", ".txt": "text", ".yaml": "yaml", ".yml": "yaml",
    ".json": "json", ".toml": "toml", ".ini": "ini", ".cfg": "ini", ".xml": "xml",
    ".dockerfile": "docker",
}
SPECIAL_NAMES = {"dockerfile": "docker", "makefile": "make", "requirements.txt": "text"}
DOC_EXTENSIONS = {".md", ".rst", ".txt"}


def classify(path: Path) -> tuple[str, str]:
    """Devolve (kind, lang) de um arquivo de repositório."""
    name, ext = path.name.lower(), path.suffix.lower()
    lang = SPECIAL_NAMES.get(name) or LANGS.get(ext, ext.lstrip(".") or "text")
    if name.startswith("readme"):
        return "readme", lang
    if ext == ".ipynb":
        return "notebook", lang
    if ext in DOC_EXTENSIONS:
        return "doc", lang
    return "code", lang


def skip_reason(path: Path, rel: Path) -> str | None:
    """Motivo para descartar o arquivo só pelo nome/caminho, ou None."""
    for part in rel.parts[:-1]:
        if part.startswith(".") or part.lower() in SKIP_DIRS:
            return f"pasta ignorada: {part}"
    name = path.name
    lower = name.lower()
    if SECRET_FILE_NAMES.match(name):
        return "possível segredo (nome)"
    if name in SKIP_FILES:
        return "lockfile/gerado"
    if lower.startswith(BOILERPLATE_PREFIXES):
        return "licença"
    if any(lower.endswith(ext) for ext in SKIP_EXTENSIONS):
        return f"extensão ignorada: {path.suffix.lower()}"
    if name.startswith(".") and name not in {".gitignore"}:
        return "arquivo oculto"
    return None


# ---------------------------------------------------------------- leitura de conteúdo

def read_text(path: Path, limit: int) -> tuple[str | None, str | None]:
    """Lê como texto. Devolve (texto, None) ou (None, motivo do descarte)."""
    size = path.stat().st_size
    if size == 0:
        return None, "vazio"
    if size > limit:
        return None, f"grande demais ({size // 1000} KB)"
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):  # UTF-16 com BOM (ex.: "pip freeze > x" no PowerShell)
        return raw.decode("utf-16").replace("\r\n", "\n"), None
    if b"\x00" in raw[:8192]:
        return None, "binário"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")  # código antigo em Windows costuma vir em cp1252/latin-1
    return text.replace("\r\n", "\n"), None


def notebook_to_text(raw: str) -> str | None:
    """Células markdown + código, sem saídas. None se o JSON for inválido."""
    try:
        nb = json.loads(raw)
    except json.JSONDecodeError:
        return None
    parts = []
    for cell in nb.get("cells", []):
        source = "".join(cell.get("source", [])).strip()
        if not source:
            continue
        if cell.get("cell_type") == "markdown":
            parts.append(f"# %% [markdown]\n{source}")
        elif cell.get("cell_type") == "code":
            parts.append(f"# %%\n{source}")
    return "\n\n".join(parts)


def redact_secrets(text: str) -> tuple[str, int]:
    """Troca segredos por [REMOVIDO]. Devolve (texto, quantos foram trocados)."""
    total = 0
    for pattern in SECRET_TOKENS:
        text, n = pattern.subn(REDACTED, text)
        total += n
    text, n = SECRET_ASSIGNMENT.subn(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}{m.group(2)}", text)
    return text, total + n


# ---------------------------------------------------------------- documentos de repositório

def github_url(repo: str | None, commit: str | None, rel: str) -> str | None:
    if not repo or not commit:
        return None
    return f"https://github.com/{repo}/blob/{commit}/{rel}"


def extract_checkout(slug: str, checkout: dict, multi: bool, skipped: list[dict], redacted: list[str]) -> list[dict]:
    base = ROOT / checkout["path"]
    repo, commit = checkout.get("repo"), checkout.get("commit")
    prefix = repo.split("/")[-1] + "/" if multi and repo else ""
    docs = []

    for path in sorted(p for p in base.rglob("*") if p.is_file()):
        rel = path.relative_to(base)
        rel_posix = rel.as_posix()
        display = prefix + rel_posix

        def skip(reason: str) -> None:
            skipped.append({"project": slug, "path": display, "reason": reason})

        reason = skip_reason(path, rel)
        if reason:
            skip(reason)
            continue

        kind, lang = classify(path)
        limit = MAX_NOTEBOOK_BYTES if kind == "notebook" else MAX_BYTES
        text, reason = read_text(path, limit)
        if reason:
            skip(reason)
            continue
        if kind == "notebook":
            text = notebook_to_text(text)
            if text is None:
                skip("notebook inválido")
                continue
            if len(text.encode()) > MAX_BYTES:
                skip("notebook grande demais mesmo sem saídas")
                continue
        if not text.strip():
            skip("vazio")
            continue
        if PRIVATE_KEY.search(text):
            skip("possível segredo (chave privada)")
            continue
        text, n_secrets = redact_secrets(text)
        if n_secrets:
            redacted.append(f"{slug}/{display} ({n_secrets})")

        docs.append({
            "doc_id": f"{slug}:{display}",
            "project": slug,
            "kind": kind,
            "lang": lang,
            "path": display,
            "url": github_url(repo, commit, rel_posix),
            "commit": commit,
            "text": text,
        })
    return docs


# ---------------------------------------------------------------- documentos de rag-data/

def rag_doc(doc_id: str, project: str | None, kind: str, path: Path, text: str, lang: str) -> dict:
    return {
        "doc_id": doc_id,
        "project": project,
        "kind": kind,
        "lang": lang,
        "path": path.relative_to(ROOT).as_posix(),
        "url": None,
        "commit": None,
        "text": text,
    }


def extract_profile() -> list[dict]:
    files = [("bio.md", "profile", "markdown"), ("links.yaml", "profile", "yaml"), ("timeline.yaml", "timeline", "yaml")]
    docs = []
    for name, kind, lang in files:
        path = PROFILE_DIR / name
        if path.exists():
            text = path.read_text(encoding="utf-8").strip()
            text = re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()  # tira notas de rascunho
            text = re.sub(r"\n{3,}", "\n\n", text)
            if lang == "markdown":
                # Rascunhos com "?" no lugar da resposta: o LLM preencheria a lacuna inventando.
                text = "\n".join(l for l in text.splitlines() if l.strip() not in {"?"} and not l.strip().startswith("? "))
                text = re.sub(r"^#{2,6} [^\n]*\s*(?=^#{1,6} |\Z)", "", text, flags=re.M).strip()  # seção vazia
            if lang == "yaml":  # comentários de linha inteira também são notas internas
                text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")).strip()
            if text:
                docs.append(rag_doc(f"_profile:{name}", None, kind, path, text, lang))
    return docs


def project_card_text(entry: dict, meta: dict) -> str:
    """Texto legível do cartão do projeto, juntando inventário + project.yaml."""
    info = {**entry, **meta}
    lines = [f"Projeto: {info.get('title', info['slug'])}"]
    fields = [
        ("one_liner", "Resumo"), ("section", "Área"), ("context", "Contexto"), ("course", "Disciplina"),
        ("status", "Status"), ("role", "Papel do Miguel"), ("team", "Equipe"), ("stack", "Tecnologias"),
        ("topics", "Tópicos"), ("period", "Período"), ("repo", "Repositório"), ("repos", "Repositórios"),
        ("demo", "Demo"), ("links", "Links"),
        # "note" fica de fora: são anotações internas do inventário, não texto para o visitante.
    ]
    for key, label in fields:
        value = info.get(key)
        if value in (None, "", [], {}, "?"):
            continue
        if isinstance(value, list):
            value = ", ".join(map(str, value))
        elif isinstance(value, dict):
            value = ", ".join(f"{k}: {v}" for k, v in value.items() if v not in (None, "?"))
        lines.append(f"{label}: {value}")
    return "\n".join(lines)


def extract_project_files(entry: dict) -> list[dict]:
    slug = entry["slug"]
    folder = PROJECTS_DIR / slug
    meta = {}
    meta_path = folder / "project.yaml"
    if meta_path.exists():
        meta = yaml.safe_load(meta_path.read_text(encoding="utf-8")) or {}
        meta.pop("source", None)  # detalhe interno da pipeline, não interessa ao visitante

    card_path = meta_path if meta_path.exists() else INVENTORY
    docs = [rag_doc(f"{slug}:_card", slug, "project_card", card_path, project_card_text(entry, meta), "text")]

    summary = folder / "summary.md"
    if summary.exists():
        text = summary.read_text(encoding="utf-8").strip()
        if text:
            docs.append(rag_doc(f"{slug}:_summary", slug, "summary", summary, text, "markdown"))
    return docs


# ---------------------------------------------------------------- main

def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="+", metavar="SLUG", help="extrai só estes projetos (o perfil sempre entra)")
    args = parser.parse_args()

    if not MANIFEST.exists():
        parser.error("data/manifest.json não existe. Rode antes: python -m pipeline.collect")

    inventory = yaml.safe_load(INVENTORY.read_text(encoding="utf-8")).get("projects", [])
    manifest = {e["slug"]: e for e in json.loads(MANIFEST.read_text(encoding="utf-8"))["projects"]}
    if args.only:
        inventory = [p for p in inventory if p["slug"] in args.only]

    documents, skipped, redacted = extract_profile(), [], []
    per_project = Counter()

    for entry in inventory:
        slug = entry["slug"]
        docs = extract_project_files(entry)
        checkouts = manifest.get(slug, {}).get("checkouts", [])
        for checkout in checkouts:
            if (ROOT / checkout["path"]).is_dir():
                docs += extract_checkout(slug, checkout, multi=len(checkouts) > 1, skipped=skipped, redacted=redacted)
        documents += docs
        per_project[slug] = len(docs)

    write_jsonl(DOCUMENTS, documents)
    write_jsonl(SKIPPED, skipped)

    kinds = Counter(d["kind"] for d in documents)
    reasons = Counter(re.split(r"[:(]", s["reason"])[0].strip() for s in skipped)
    size_mb = sum(len(d["text"].encode()) for d in documents) / 1e6
    print(f"{len(documents)} documentos ({size_mb:.1f} MB de texto) -> {DOCUMENTS.relative_to(ROOT).as_posix()}")
    print("por tipo:      " + ", ".join(f"{k}={v}" for k, v in kinds.most_common()))
    print(f"descartados:   {len(skipped)} -> {SKIPPED.relative_to(ROOT).as_posix()}")
    print("  motivos:     " + ", ".join(f"{k}={v}" for k, v in reasons.most_common()))
    for s in skipped:
        if "segredo" in s["reason"]:
            print(f"  descartado por segredo: {s['project']}/{s['path']}")
    if redacted:
        print(f"segredos trocados por {REDACTED} em {len(redacted)} arquivo(s):")
        for r in redacted:
            print(f"  {r}")
    print("maiores projetos: " + ", ".join(f"{k}={v}" for k, v in per_project.most_common(5)))


if __name__ == "__main__":
    main()
