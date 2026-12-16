"""Chunking: quebra data/documents.jsonl em pedaços prontos para busca (data/chunks.jsonl).

Estratégia por tipo de documento:
- código Python: por função/classe (módulo ast); classes grandes viram um chunk por método
- outro código: blocos de linhas, cortando de preferência em linha em branco
- Markdown (README, docs, summary, bio): por seção de título, com o caminho da seção no chunk
- notebooks: por grupo de células
- cartões de projeto e YAML do perfil: inteiros

Todo chunk começa com um cabeçalho (projeto, arquivo, símbolo/seção): isso ajuda muito a busca.

Uso (a partir da raiz do projeto):
    python -m pipeline.chunk
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import warnings
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCUMENTS = ROOT / "data" / "documents.jsonl"
CHUNKS = ROOT / "data" / "chunks.jsonl"

TARGET_TOKENS = 500   # tamanho que buscamos ao juntar pedaços pequenos
MAX_TOKENS = 800      # teto: acima disso o pedaço é subdividido
OVERLAP_CODE = 5      # linhas repetidas entre dois pedaços de um bloco grande de código
OVERLAP_TEXT = 2      # idem para texto


def tokens(text: str) -> int:
    """Estimativa barata: ~4 caracteres por token. Bom o bastante para decidir cortes."""
    return len(text) // 4 + 1


@dataclass
class Piece:
    """Um trecho contínuo de um documento, antes de virar chunk."""
    start: int            # linha inicial (1-based, inclusiva)
    end: int              # linha final (inclusiva)
    text: str
    label: str | None = None   # símbolo (código) ou seção (markdown)


# ---------------------------------------------------------------- cortes por linha (base de tudo)

def split_lines(lines: list[str], first_line: int, overlap: int, label: str | None = None) -> list[Piece]:
    """Divide linhas em pedaços de até MAX_TOKENS, cortando de preferência numa linha em branco.

    lines: as linhas do trecho; first_line: número real da primeira delas no arquivo.
    """
    pieces: list[Piece] = []
    i = 0
    while i < len(lines):
        size, j, last_blank = 0, i, None
        while j < len(lines):
            line_tokens = tokens(lines[j]) + 1
            if size + line_tokens > MAX_TOKENS and j > i:
                break
            size += line_tokens
            if not lines[j].strip() and size > TARGET_TOKENS // 2:
                last_blank = j
            j += 1
        end = j
        if end < len(lines) and last_blank is not None and last_blank > i:
            end = last_blank + 1          # corta logo depois da linha em branco
        chunk_lines = lines[i:end]

        if len(chunk_lines) == 1 and tokens(chunk_lines[0]) > MAX_TOKENS:
            # Uma única linha gigante (JSON/HTML minificado): corta por caracteres.
            line = chunk_lines[0]
            step = MAX_TOKENS * 4
            for k in range(0, len(line), step):
                pieces.append(Piece(first_line + i, first_line + i, line[k:k + step], label))
        else:
            pieces.append(Piece(first_line + i, first_line + end - 1, "\n".join(chunk_lines), label))

        if end >= len(lines):
            break
        i = max(end - overlap, i + 1)     # sobreposição, garantindo que sempre avança
    return [p for p in pieces if p.text.strip()]


def compact_labels(labels: list[str]) -> str | None:
    """Resume os rótulos de pedaços juntados: tira repetidos e caminhos já cobertos, no máx. 3."""
    unique = list(dict.fromkeys(labels))
    # "Guia > Instalação" já diz "Guia"; "Access.run" já diz "Access".
    keep = [l for l in unique if not any(o != l and (o.startswith(l + " > ") or o.startswith(l + ".")) for o in unique)]
    if not keep:
        return None
    shown = ", ".join(keep[:3])
    return shown + (f" (+{len(keep) - 3})" if len(keep) > 3 else "")


def merge_small(pieces: list[Piece], joiner: str = "\n\n") -> list[Piece]:
    """Junta pedaços vizinhos pequenos até TARGET_TOKENS (ex.: várias funções curtas)."""
    merged: list[Piece] = []
    for p in pieces:
        last = merged[-1] if merged else None
        if last and tokens(last.text) + tokens(p.text) <= TARGET_TOKENS:
            labels = (last.labels if hasattr(last, "labels") else [last.label]) + [p.label]
            new = Piece(last.start, p.end, last.text + joiner + p.text, None)
            new.labels = [l for l in labels if l]
            new.label = compact_labels(new.labels)
            merged[-1] = new
        else:
            merged.append(p)
    return merged


# ---------------------------------------------------------------- código Python

def node_span(node: ast.AST) -> tuple[int, int]:
    """Linhas de um def/class, incluindo decoradores."""
    start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
    return start, node.end_lineno


DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def python_segments(body: list[ast.stmt], lines: list[str], lo: int, hi: int, prefix: str = "") -> list[Piece]:
    """Divide as linhas lo..hi em segmentos: cada def/class é um, o código entre eles é outro."""
    segments: list[Piece] = []
    cursor = lo

    def add_gap(until: int) -> None:
        if until >= cursor:
            text = "\n".join(lines[cursor - 1:until])
            if text.strip():
                segments.append(Piece(cursor, until, text, prefix.rstrip(".") or None))

    for node in body:
        if not isinstance(node, DEFS):
            continue
        start, end = node_span(node)
        add_gap(start - 1)
        name = prefix + node.name
        text = "\n".join(lines[start - 1:end])
        if tokens(text) <= MAX_TOKENS:
            segments.append(Piece(start, end, text, name))
        elif isinstance(node, ast.ClassDef):
            # Classe grande: um segmento por método (o resto da classe vira segmentos próprios).
            segments += python_segments(node.body, lines, start, end, prefix=name + ".")
        else:
            segments += split_lines(lines[start - 1:end], start, OVERLAP_CODE, name)
        cursor = end + 1
    add_gap(hi)

    # Trechos entre defs que ficaram grandes demais (ex.: script sem funções).
    result: list[Piece] = []
    for s in segments:
        if tokens(s.text) > MAX_TOKENS:
            result += split_lines(s.text.split("\n"), s.start, OVERLAP_CODE, s.label)
        else:
            result.append(s)
    return result


def chunk_python(text: str) -> list[Piece]:
    lines = text.split("\n")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")    # ex.: "invalid escape sequence" em código antigo
            tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return chunk_lines(text, OVERLAP_CODE)   # código Python 2 ou com erro: cai no corte por linhas
    return merge_small(python_segments(tree.body, lines, 1, len(lines)))


def chunk_lines(text: str, overlap: int) -> list[Piece]:
    return split_lines(text.split("\n"), 1, overlap)


# ---------------------------------------------------------------- Markdown

HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def chunk_markdown(text: str) -> list[Piece]:
    lines = text.split("\n")
    sections: list[Piece] = []
    path: list[tuple[int, str]] = []   # pilha de (nível, título)
    start, in_fence = 1, False

    def close(until: int) -> None:
        body = "\n".join(lines[start - 1:until])
        if body.strip():
            label = " > ".join(t for _, t in path) or None
            sections.append(Piece(start, until, body, label))

    for n, line in enumerate(lines, 1):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence          # "#" dentro de bloco de código não é título
        m = None if in_fence else HEADING.match(line)
        if m:
            close(n - 1)
            level, title = len(m.group(1)), m.group(2)
            path = [(l, t) for l, t in path if l < level] + [(level, title)]
            start = n
    close(len(lines))

    result: list[Piece] = []
    for s in sections:
        if tokens(s.text) > MAX_TOKENS:
            result += split_lines(s.text.split("\n"), s.start, OVERLAP_TEXT, s.label)
        else:
            result.append(s)
    return merge_small(result)


# ---------------------------------------------------------------- notebooks

def chunk_notebook(text: str) -> list[Piece]:
    """O extract grava as células separadas por linhas '# %%'. Agrupa células até o alvo."""
    lines = text.split("\n")
    cells: list[Piece] = []
    start = 1
    for n, line in enumerate(lines + ["# %%"], 1):
        if line.startswith("# %%") and n > start:
            body = "\n".join(lines[start - 1:n - 1])
            if body.strip():
                cells.append(Piece(start, n - 1, body))
            start = n
    result: list[Piece] = []
    for c in cells:
        result += split_lines(c.text.split("\n"), c.start, OVERLAP_CODE) if tokens(c.text) > MAX_TOKENS else [c]
    return merge_small(result)


# ---------------------------------------------------------------- despacho e montagem

WHOLE_KINDS = {"project_card", "timeline"}


def pieces_for(doc: dict) -> list[Piece]:
    kind, lang, text = doc["kind"], doc["lang"], doc["text"]
    if kind in WHOLE_KINDS or lang == "yaml" and kind == "profile":
        n_lines = text.count("\n") + 1
        return [Piece(1, n_lines, text)] if tokens(text) <= MAX_TOKENS else chunk_lines(text, OVERLAP_TEXT)
    if kind == "notebook":
        return chunk_notebook(text)
    if lang == "markdown" or kind in {"readme", "summary"} and lang in {"markdown", "text"}:
        return chunk_markdown(text)
    if lang == "python":
        return chunk_python(text)
    if kind == "code":
        return merge_small(chunk_lines(text, OVERLAP_CODE), joiner="\n")
    return merge_small(chunk_lines(text, OVERLAP_TEXT), joiner="\n")


def header(doc: dict, piece: Piece) -> str:
    who = f"projeto: {doc['project']}" if doc["project"] else "perfil do Miguel"
    parts = [who, f"arquivo: {doc['path']}"]
    if piece.label:
        kind_label = "seção" if doc["kind"] in {"readme", "doc", "summary", "profile"} else "símbolo"
        parts.append(f"{kind_label}: {piece.label}")
    return "# " + " | ".join(parts)


def chunk_url(doc: dict, piece: Piece) -> str | None:
    url = doc.get("url")
    if not url:
        return None
    # Âncora de linhas só faz sentido para código (no Markdown o GitHub mostra o texto renderizado,
    # e no notebook as linhas não batem com o .ipynb).
    if doc["kind"] == "code":
        return f"{url}#L{piece.start}-L{piece.end}"
    return url


def make_chunks(doc: dict) -> list[dict]:
    chunks = []
    for piece in pieces_for(doc):
        text = header(doc, piece) + "\n" + piece.text.strip("\n")
        chunks.append({
            "chunk_id": hashlib.sha1(text.encode("utf-8")).hexdigest()[:16],
            "doc_id": doc["doc_id"],
            "project": doc["project"],
            "kind": doc["kind"],
            "lang": doc["lang"],
            "path": doc["path"],
            "symbol": piece.label,
            "start_line": piece.start,
            "end_line": piece.end,
            "url": chunk_url(doc, piece),
            "tokens": tokens(text),
            "text": text,
        })
    return chunks


def main() -> None:
    if not DOCUMENTS.exists():
        raise SystemExit("data/documents.jsonl não existe. Rode antes: python -m pipeline.extract")

    with DOCUMENTS.open(encoding="utf-8") as f:
        documents = [json.loads(line) for line in f]

    chunks, seen = [], Counter()
    for doc in documents:
        for c in make_chunks(doc):
            # O id é o hash do texto (é ele que permite pular embeddings repetidos).
            # Dois chunks idênticos no mesmo arquivo ganham um sufixo para o id continuar único.
            seen[c["chunk_id"]] += 1
            if seen[c["chunk_id"]] > 1:
                c["chunk_id"] += f"-{seen[c['chunk_id']]}"
            chunks.append(c)

    CHUNKS.parent.mkdir(parents=True, exist_ok=True)
    tmp = CHUNKS.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    tmp.replace(CHUNKS)

    sizes = sorted(c["tokens"] for c in chunks)
    kinds = Counter(c["kind"] for c in chunks)
    print(f"{len(documents)} documentos -> {len(chunks)} chunks -> {CHUNKS.relative_to(ROOT).as_posix()}")
    print(f"tokens por chunk: mediana {sizes[len(sizes) // 2]}, p90 {sizes[int(len(sizes) * 0.9)]}, "
          f"máx {sizes[-1]}, total {sum(sizes):,}")
    print("por tipo: " + ", ".join(f"{k}={v}" for k, v in kinds.most_common()))


if __name__ == "__main__":
    main()
