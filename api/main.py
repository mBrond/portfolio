from fastapi import FastAPI, HTTPException, Request
from pipeline.index import EMBED_MODEL, ollama, open_collection

import json
import logging
from dataclasses import asdict
from fastapi.responses import StreamingResponse

from api.schemas import ChatRequest
from rag.generate import answer_stream, resolve_sources

from fastapi.middleware.cors import CORSMiddleware
from config import ALLOWED_ORIGINS, RATE_LIMIT_PER_MIN

import time
from collections import defaultdict, deque

log = logging.getLogger("api")

app = FastAPI(title="Portifolio RAG")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)



_hits:dict[str, deque] = defaultdict(deque)
def check_rate_limit(ip: str)->None:

    now = time.monotonic() #350

    q = _hits[ip] #[100, 123, 344]

    
    while q and now -q[0] >=60: #se faz mais de 60s que teve a consulta
        q.popleft()

    if len(q) >= RATE_LIMIT_PER_MIN:
        raise HTTPException(status_code=429, detail="So many questions. Wait a little to ask again.")

    q.append(now)




@app.get("/health")
def health():
    try:
        ollama("/api/tags", timeout=5)
        ollama_ok = True
    except Exception:
        ollama_ok = False

    chunks = open_collection(EMBED_MODEL, reset=False).count()
    return {"ollama": ollama_ok, "chunks": chunks}


# ---- chat


def sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

@app.post("/chat")
def chat(req: ChatRequest, request: Request):

    try:
        check_rate_limit(request.client.host)
    except HTTPException as e:
        log.warning("Rate limit to %s", request.client.host)
        raise

    
    history = [m.model_dump() for m in req.history]

    def events():
        try:
            chunks, stream = answer_stream(req.question, history)
            parts = []
            for piece in stream:
                parts.append(piece)
                yield sse("token", {"text": piece})
            sources, cited = resolve_sources("".join(parts), chunks)
            yield sse("done", {"sources": [asdict(s) for s in sources], "cited": cited})
        except Exception as e:
            log.exception("falha no /chat")
            yield sse("error", {"message": "Assistente indisponível no momento. Tente de novo em instantes."})


    
    
    

    return StreamingResponse(events(), media_type="text/event-stream")