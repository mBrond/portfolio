"""Recuperação: dada uma pergunta, devolve os chunks mais relevantes do banco vetorial.

Duas camadas:
1. busca vetorial pura no Chroma (o que o `pipeline.index --query` já fazia);
2. ajustes por cima, cada um ligável/desligável para a avaliação medir o efeito:
   - filtro de projeto: se a pergunta cita um projeto pelo nome, busca só nele;
   - penalidade de empacotamento: setup.py, pyproject.toml etc. descem no ranking;
   - diversidade: no máximo MAX_PER_DOC chunks do mesmo arquivo;
   - cartão do projeto: entra sempre que o projeto foi detectado.

Uso:
    python -m rag.retrieve "como o hidroaccess acessa a API da ANA?"
    python -m rag.retrieve "..." --raw      # só a busca vetorial, para comparar
"""
from __future__ import annotations

import argparse
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from pipeline.index import EMBED_MODEL, check_model, embed, open_collection

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "rag-data" / "inventory.yaml"

CANDIDATES = 40          # quantos resultados brutos buscar antes de reordenar
MAX_PER_DOC = 2
PACKAGING_PENALTY = 0.05
PACKAGING_FILES = {
    "setup.py", "setup.cfg", "pyproject.toml", "manifest.in", "requirements.txt",
    "package.json", "pom.xml", "build.gradle", "settings.gradle", "__init__.py",
}


@dataclass
class Options:
    """Quais ajustes usar. Options.raw() = busca vetorial pura."""
    project_filter: bool = True
    packaging_penalty: bool = True
    diversity: bool = True
    project_card: bool = True

    @classmethod
    def raw(cls) -> "Options":
        return cls(False, False, False, False)


@dataclass
class Chunk:
    chunk_id: str
    text: str
    score: float                      # similaridade de cosseno (1 = idêntico)
    meta: dict = field(default_factory=dict)

    @property
    def project(self) -> str | None:
        return self.meta.get("project")

    @property
    def path(self) -> str:
        return self.meta.get("path", "")


# ---------------------------------------------------------------- detecção de projeto

def _aliases() -> dict[str, str]:
    """Nome -> slug: slug, título e nome do repositório de cada projeto."""
    projects = yaml.safe_load(INVENTORY.read_text(encoding="utf-8")).get("projects", [])
    aliases = {}
    for p in projects:
        names = {p["slug"], p["slug"].replace("-", " "), str(p.get("title", ""))}
        for repo in [p.get("repo")] + list(p.get("repos") or []):
            if repo:
                names.add(repo.split("/")[-1])
        for name in names:
            name = name.split(":")[0].strip().lower()   # "SGIS: Google sign-in" -> "sgis"
            if len(name) >= 4:                             # evita apelidos curtos demais
                aliases.setdefault(name, p["slug"])
    return aliases


_ALIASES: dict[str, str] | None = None


def detect_project(question: str) -> str | None:
    """Devolve o slug se a pergunta cita exatamente um projeto; senão None."""
    global _ALIASES
    if _ALIASES is None:
        _ALIASES = _aliases()
    q = question.lower()
    found = {slug for name, slug in _ALIASES.items() if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", q)}
    return found.pop() if len(found) == 1 else None


# ---------------------------------------------------------------- busca

def _search(collection, vector: list[float], n: int, where: dict | None) -> list[Chunk]:
    res = collection.query(
        query_embeddings=[vector], n_results=n, where=where,
        include=["documents", "metadatas", "distances"],
    )
    return [
        Chunk(cid, doc, 1 - dist, meta)
        for cid, doc, meta, dist in zip(res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0])
    ]


def retrieve(question: str, k: int = 8, project: str | None = None, options: Options | None = None) -> list[Chunk]:
    """A interface que a geração (e a API) vão usar."""
    options = options or Options()
    collection = open_collection(EMBED_MODEL, reset=False)
    vector = embed([question], EMBED_MODEL, "query")[0]

    if project is None and options.project_filter:
        project = detect_project(question)
    where = {"project": project} if project else None
    n = min(CANDIDATES if options != Options.raw() else k, collection.count())
    results = _search(collection, vector, n, where)

    if options.packaging_penalty:
        for c in results:
            if Path(c.path).name.lower() in PACKAGING_FILES:
                c.score -= PACKAGING_PENALTY
        results.sort(key=lambda c: c.score, reverse=True)

    if options.diversity:
        per_doc: dict[str, int] = {}
        kept = []
        for c in results:
            doc = c.meta.get("doc_id", c.chunk_id)
            if per_doc.get(doc, 0) < MAX_PER_DOC:
                kept.append(c)
                per_doc[doc] = per_doc.get(doc, 0) + 1
        results = kept

    results = results[:k]

    if options.project_card and project and not any(c.meta.get("kind") == "project_card" for c in results):
        card = collection.get(where={"$and": [{"project": project}, {"kind": "project_card"}]},
                              include=["documents", "metadatas"])
        if card["ids"]:
            results = results[:k - 1] + [Chunk(card["ids"][0], card["documents"][0], 0.0, card["metadatas"][0])]

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question")
    parser.add_argument("-k", type=int, default=8)
    parser.add_argument("--raw", action="store_true", help="só a busca vetorial, sem ajustes")
    args = parser.parse_args()

    check_model(EMBED_MODEL)
    detected = detect_project(args.question)
    if detected and not args.raw:
        print(f"(projeto detectado: {detected})")
    for rank, c in enumerate(retrieve(args.question, args.k, options=Options.raw() if args.raw else None), 1):
        where = c.path + (f" ({c.meta['symbol']})" if c.meta.get("symbol") else "")
        print(f"{rank}. [{c.score:.3f}] {c.project or 'perfil'}: {where}")


if __name__ == "__main__":
    main()
