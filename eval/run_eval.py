"""Avaliação da recuperação: roda eval/questions.yaml e mede hit@k e MRR.

- hit@k: fração das perguntas em que algum alvo apareceu entre os k primeiros.
- MRR: média de 1/posição do primeiro acerto (1 = sempre em 1º; 0,5 = em média em 2º).

Compara a busca vetorial pura ("raw") com os ajustes do rag.retrieve ("ajustado").

Uso:
    python -m eval.run_eval
    python -m eval.run_eval -k 5 --verbose
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from pipeline.index import EMBED_MODEL, check_model
from rag.retrieve import Options, retrieve

QUESTIONS = Path(__file__).resolve().parent / "questions.yaml"


def matches(chunk, target: dict) -> bool:
    if chunk.project != target.get("project"):
        return False
    return target.get("path") is None or target["path"].lower() in chunk.path.lower()


def first_hit(chunks, targets: list[dict]) -> int | None:
    """Posição (1-based) do primeiro chunk que bate com algum alvo."""
    for rank, c in enumerate(chunks, 1):
        if any(matches(c, t) for t in targets):
            return rank
    return None


def evaluate(questions: list[dict], k: int, options: Options) -> tuple[float, float, list]:
    hits, rr, misses = 0, 0.0, []
    for item in questions:
        chunks = retrieve(item["q"], k=k, options=options)
        rank = first_hit(chunks, item["expect"])
        if rank:
            hits += 1
            rr += 1 / rank
        else:
            misses.append((item["q"], [f"{c.project or 'perfil'}:{c.path}" for c in chunks[:3]]))
    n = len(questions)
    return hits / n, rr / n, misses


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-k", type=int, default=8)
    parser.add_argument("--verbose", action="store_true", help="mostra as perguntas que erraram")
    args = parser.parse_args()

    check_model(EMBED_MODEL)
    questions = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))
    print(f"{len(questions)} perguntas | modelo: {EMBED_MODEL} | k={args.k}\n")
    print(f"{'modo':<10} {'hit@k':>7} {'MRR':>6}")

    for name, options in [("raw", Options.raw()), ("ajustado", Options())]:
        hit, mrr, misses = evaluate(questions, args.k, options)
        print(f"{name:<10} {hit:>7.0%} {mrr:>6.2f}")
        if args.verbose and misses:
            for q, top in misses:
                print(f"   errou: {q}\n          top-3: {', '.join(top)}")


if __name__ == "__main__":
    main()
