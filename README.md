# Portfólio com assistente RAG

Site pessoal do Miguel Brondani com um chat que responde perguntas sobre os projetos e a
trajetória dele, **citando as fontes**: arquivos de código, READMEs e textos curados.

O chat não é um LLM "solto": cada resposta é gerada a partir de trechos recuperados dos
repositórios, e os números `[1]`, `[2]` na resposta apontam para o arquivo exato no GitHub.

## Como funciona


| Etapa | Onde | O que faz |
|---|---|---|
| Dados curados | `rag-data/` | Fonte única de verdade: lista de projetos, bio, linha do tempo, links, resumos. Ver [`rag-data/README.md`](rag-data/README.md). |
| Coleta | `pipeline/collect.py` | Clona ou atualiza os repositórios em `data/repos/` e grava o commit de cada um em `data/manifest.json`. |
| Extração | `pipeline/extract.py` | Transforma repositórios e perfil em `data/documents.jsonl`. Ignora binários, datasets e arquivos gerados, descarta arquivos de credenciais e mascara chaves de API. |
| Chunking | `pipeline/chunk.py` | Divide em pedaços de ~500 tokens: Python por função/classe, Markdown por seção, notebooks por célula. Saída em `data/chunks.jsonl`. |
| Índice | `pipeline/index.py` | Gera embeddings (Ollama, `bge-m3`) e grava no Chroma em `data/chroma/`. Incremental: só embeda o que mudou. |
| Recuperação | `rag/retrieve.py` | Busca vetorial + filtro por projeto citado na pergunta, penalidade para arquivos de empacotamento, diversidade de documentos e cartão do projeto. |
| Geração | `rag/generate.py`, `rag/llm.py` | Monta o prompt com os trechos, pede citações `[n]` e responde no idioma da pergunta. O provedor de LLM é trocável (`LLM_PROVIDER`). |
| Avaliação | `eval/` | 24 perguntas com resposta esperada; mede hit@k e MRR da recuperação. |
| API | `api/` | FastAPI com `GET /health` e `POST /chat` em streaming (SSE), CORS e limite de requisições por IP. |
| Site | `site/` | Astro, gerado a partir de `rag-data/`. Visual de "caderno de pesquisa", responsivo, com o chat ligado à API. |

## Estrutura

```
portifolio/
├── rag-data/        dados curados (entram no git)
├── pipeline/        coleta, extração, chunking, índice
├── rag/             recuperação, geração, provedor de LLM
├── eval/            perguntas de teste e métricas
├── api/             FastAPI (main.py, schemas.py)
├── config.py        configuração da API por variáveis de ambiente
├── site/            site em Astro
└── data/            tudo que é gerado (fora do git)
```

## Rodando localmente

Pré-requisitos: Python 3.12+, Node 22+, Git e [Ollama](https://ollama.com).

```powershell
# 1. Ambiente Python
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt

# 2. Modelos do Ollama (embeddings e chat)
ollama pull bge-m3
ollama pull qwen2.5:3b
```

### Montar a base do chat

```powershell
python -m pipeline.collect      # clona/atualiza os repositórios
python -m pipeline.extract      # gera data/documents.jsonl
python -m pipeline.chunk        # gera data/chunks.jsonl
python -m pipeline.index        # embeddings + Chroma
```

Todos aceitam `--only <slug>` (exceto `chunk` e `index`, que trabalham sobre o que foi extraído).
Depois de editar só textos em `rag-data/`, basta rodar a partir de `extract`.

Testes rápidos:

```powershell
python -m pipeline.index --query "como o hidroaccess acessa a API da ANA?"
python -m rag.retrieve "ele já fez algum compilador?"
python -m rag.generate "quais projetos ele fez com IA?" --show-context
python -m eval.run_eval --verbose
```

### API

```powershell
uvicorn api.main:app --reload
```

Documentação interativa em http://localhost:8000/docs.

### Site

```powershell
cd site
npm install
npm run dev
```

Abre em http://localhost:4321. Para testar no celular (mesma rede Wi-Fi): `npm run dev -- --host`.

## Configuração

Tudo por variáveis de ambiente, com padrões para desenvolvimento.

| Variável | Padrão | Uso |
|---|---|---|
| `OLLAMA_URL` | `http://localhost:11434` | Endereço do Ollama (índice e chat) |
| `EMBED_MODEL` | `bge-m3` | Modelo de embeddings. Trocar exige `python -m pipeline.index --reset` |
| `CHAT_MODEL` | `qwen2.5:3b` | Modelo que gera as respostas |
| `LLM_PROVIDER` | `ollama` | Provedor de LLM |
| `ALLOWED_ORIGINS` | `http://localhost:4321` | Origens liberadas no CORS, separadas por vírgula |
| `RATE_LIMIT_PER_MIN` | `10` | Perguntas por minuto por IP |
| `MAX_QUESTION_CHARS` | `500` | Tamanho máximo da pergunta |
| `MAX_HISTORY` | `6` | Mensagens de histórico aceitas por pedido |
| `PUBLIC_API_URL` | `http://localhost:8000` | (site) Endereço da API usado pelo chat |

## Adicionando um projeto

1. Adicione uma linha em `rag-data/inventory.yaml` com `slug`, `title`, `one_liner`, `section` e a fonte (`github`, `local` ou `none`).
2. Opcional: copie `rag-data/projects/_template/` para `rag-data/projects/<slug>/` e escreva o `summary.md` (aparece no site como "Saiba mais").
3. Rode o pipeline a partir de `collect` (ou `extract`, se não houver código novo).

Código privado vai em `rag-data/projects/<slug>/code/`: o chat usa, mas a pasta fica fora do git.

## Privacidade e segurança

- O chat só conhece o que está em `rag-data/` e nos repositórios listados lá.
- A extração descarta arquivos com cara de credencial (`.env`, `credenciais`, `senha`...) e
  arquivos com chaves privadas, e substitui tokens conhecidos (OpenAI, Google, GitHub, AWS) por `[REMOVIDO]`.
- A resposta do LLM nunca é inserida como HTML no site.