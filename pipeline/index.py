"""Embeddings e indexação: grava data/chunks.jsonl no banco vetorial (Chroma, em data/chroma/).

Os embeddings vêm do Ollama rodando no seu PC. Só os chunks novos são calculados:
o chunk_id é o hash do texto, então um chunk que não mudou já está no banco.

Uso (a partir da raiz do projeto, com o Ollama aberto):
    python -m pipeline.index                       # indexa o que mudou
    python -m pipeline.index --reset               # apaga a coleção e indexa tudo de novo
    python -m pipeline.index --query "como o hidroaccess acessa a API da ANA?"

Modelo: variável de ambiente EMBED_MODEL (padrão: bge-m3). Trocar de modelo exige --reset.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import chromadb

ROOT = Path(__file__).resolve().parent.parent
CHUNKS = ROOT / "data" / "chunks.jsonl"
CHROMA_DIR = ROOT / "data" / "chroma"
COLLECTION = "portfolio"

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "bge-m3")
BATCH_SIZE = 32

# Alguns modelos foram treinados com um prefixo que diz se o texto é documento ou pergunta.
# Usar o prefixo certo melhora a busca; modelos fora desta tabela não usam prefixo.
PREFIXES = {
    "nomic-embed-text": ("search_document: ", "search_query: "),
    "mxbai-embed-large": ("", "Represent this sentence for searching relevant passages: "),
    "qwen3-embedding": ("", "Instruct: Given a question, retrieve relevant code or documentation\nQuery: "),
}


# ---------------------------------------------------------------- Ollama

def ollama(path: str, payload: dict | None = None, timeout: int = 300) -> dict:
    """Chamada HTTP mínima ao Ollama (sem dependência extra: só a biblioteca padrão)."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        OLLAMA_URL + path, data=data, headers={"Content-Type": "application/json"},
        method="POST" if data else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def prefixes(model: str) -> tuple[str, str]:
    base = model.split(":")[0]
    return PREFIXES.get(base, ("", ""))


def check_model(model: str) -> None:
    """Falha cedo, com uma mensagem útil, se o Ollama está fechado ou sem o modelo."""
    try:
        tags = ollama("/api/tags", timeout=10)
    except (urllib.error.URLError, ConnectionError) as exc:
        sys.exit(f"Não consegui falar com o Ollama em {OLLAMA_URL} ({exc}). Ele está aberto?")
    installed = [m["name"] for m in tags.get("models", [])]
    wanted = model if ":" in model else model + ":latest"
    if wanted not in installed and model not in installed:
        sys.exit(
            f"O modelo '{model}' não está no Ollama.\n"
            f"Instalados: {', '.join(installed) or '(nenhum)'}\n"
            f"Baixe com: ollama pull {model}   (ou escolha outro com EMBED_MODEL=...)"
        )


def embed(texts: list[str], model: str, kind: str) -> list[list[float]]:
    """kind = 'document' ou 'query' (define o prefixo)."""
    doc_prefix, query_prefix = prefixes(model)
    prefix = doc_prefix if kind == "document" else query_prefix
    result = ollama("/api/embed", {"model": model, "input": [prefix + t for t in texts]})
    return result["embeddings"]


# ---------------------------------------------------------------- Chroma

def open_collection(model: str, reset: bool) -> chromadb.Collection:
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    if reset:
        try:
            client.delete_collection(COLLECTION)
            print("coleção apagada (--reset)")
        except Exception:
            pass  # não existia
    collection = client.get_or_create_collection(
        COLLECTION,
        metadata={"embed_model": model, "hnsw:space": "cosine"},
        embedding_function=None,  # nós mesmos calculamos os vetores
    )
    stored = (collection.metadata or {}).get("embed_model")
    if stored and stored != model:
        sys.exit(
            f"A coleção foi indexada com '{stored}', mas EMBED_MODEL é '{model}'.\n"
            "Vetores de modelos diferentes não se comparam. Rode com --reset para reindexar tudo."
        )
    return collection


def chroma_metadata(chunk: dict) -> dict:
    """Chroma só aceita str/int/float/bool nos metadados (sem None e sem listas)."""
    keys = ["doc_id", "project", "kind", "lang", "path", "symbol", "start_line", "end_line", "url"]
    return {k: chunk[k] for k in keys if chunk.get(k) is not None}


# ---------------------------------------------------------------- comandos

def index(model: str, reset: bool) -> None:
    if not CHUNKS.exists():
        sys.exit("data/chunks.jsonl não existe. Rode antes: python -m pipeline.chunk")
    with CHUNKS.open(encoding="utf-8") as f:
        chunks = {c["chunk_id"]: c for c in map(json.loads, f)}

    check_model(model)
    collection = open_collection(model, reset)

    existing = set(collection.get(include=[])["ids"])
    to_add = [c for cid, c in chunks.items() if cid not in existing]
    to_delete = sorted(existing - chunks.keys())
    print(f"{len(chunks)} chunks | já no banco: {len(existing & chunks.keys())} | "
          f"novos: {len(to_add)} | removidos: {len(to_delete)} | modelo: {model}")

    if to_delete:
        collection.delete(ids=to_delete)

    start = time.time()
    for i in range(0, len(to_add), BATCH_SIZE):
        batch = to_add[i:i + BATCH_SIZE]
        vectors = embed([c["text"] for c in batch], model, "document")
        # Gravar a cada lote: se o script cair, o que já foi feito não se perde.
        collection.upsert(
            ids=[c["chunk_id"] for c in batch],
            embeddings=vectors,
            documents=[c["text"] for c in batch],
            metadatas=[chroma_metadata(c) for c in batch],
        )
        done = i + len(batch)
        rate = done / max(time.time() - start, 1e-9)
        eta = (len(to_add) - done) / rate if rate else 0
        print(f"\r  {done}/{len(to_add)} embeddings ({rate:.1f}/s, faltam ~{eta:.0f}s)", end="", flush=True)
    if to_add:
        print()

    print(f"pronto: {collection.count()} chunks na coleção '{COLLECTION}' ({CHROMA_DIR.relative_to(ROOT).as_posix()})")


def query(model: str, question: str, k: int) -> None:
    """Busca rápida para conferir se o índice faz sentido (prévia do sistema de recuperação)."""
    check_model(model)
    collection = open_collection(model, reset=False)
    if collection.count() == 0:
        sys.exit("A coleção está vazia. Rode antes: python -m pipeline.index")
    vector = embed([question], model, "query")[0]
    res = collection.query(query_embeddings=[vector], n_results=k, include=["metadatas", "distances"])
    for rank, (meta, dist) in enumerate(zip(res["metadatas"][0], res["distances"][0]), 1):
        where = meta.get("path", "")
        if meta.get("symbol"):
            where += f" ({meta['symbol']})"
        print(f"{rank}. [{1 - dist:.3f}] {meta.get('project') or 'perfil'}: {where}")
        if meta.get("url"):
            print(f"   {meta['url']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="apaga a coleção e reindexa tudo")
    parser.add_argument("--query", metavar="PERGUNTA", help="em vez de indexar, faz uma busca de teste")
    parser.add_argument("-k", type=int, default=8, help="quantos resultados na busca de teste (padrão 8)")
    args = parser.parse_args()

    if args.query:
        query(EMBED_MODEL, args.query, args.k)
    else:
        index(EMBED_MODEL, args.reset)


if __name__ == "__main__":
    main()
