# Site do portfólio

Site estático em [Astro](https://astro.build) que mostra o perfil e os projetos e traz o chat
do assistente RAG. Todo o conteúdo vem de `../rag-data/`: o site não tem texto próprio sobre
os projetos, então editar o `inventory.yaml` ou o `bio.md` atualiza o site e o chat ao mesmo tempo.

Visão geral do sistema todo (pipeline, API, chat): [README da raiz](../README.md).

## Rodando

```powershell
npm install
npm run dev        # http://localhost:4321
npm run build      # gera o site estático em dist/
npm run preview    # serve o dist/ para conferir o build
```

Para abrir no celular (mesma rede Wi-Fi): `npm run dev -- --host` e acesse o IP do PC na porta 4321.

O chat precisa da API rodando (`uvicorn api.main:app` na raiz). Sem ela, o resto do site funciona
normalmente e o chat mostra uma mensagem de erro.

## Configuração

| Variável | Padrão | Uso |
|---|---|---|
| `PUBLIC_API_URL` | `http://localhost:8000` | Endereço da API usado pelo chat |

Defina num arquivo `site/.env` (fora do git), por exemplo `PUBLIC_API_URL=http://192.168.0.15:8000`.
A origem do site precisa estar no `ALLOWED_ORIGINS` da API.

## De onde vem cada coisa

| No site | Arquivo |
|---|---|
| Nome, função e links do topo | `src/components/Header.astro` + `rag-data/profile/links.yaml` |
| Sobre mim | `rag-data/profile/bio.md` |
| Foto | `public/foto.jpg` |
| Lista de projetos e seções | `rag-data/inventory.yaml` (`title`, `one_liner`, `section`, `repo`, `demo`, `links`) |
| "Saiba mais" de um projeto | `rag-data/projects/<slug>/summary.md` |
| Nomes das seções | `SECTIONS` em `src/lib/projects.ts` |

## Estrutura

```
site/
├── astro.config.mjs        libera a leitura de ../rag-data (vite.server.fs.allow)
├── public/                 arquivos servidos como estão (foto, favicon)
└── src/
    ├── content.config.ts   coleções: projects (inventory.yaml) e summaries (summary.md)
    ├── lib/projects.ts     agrupa os projetos por seção e monta os links do GitHub
    ├── pages/index.astro   página única, com a grade do layout
    ├── styles/global.css   cores, fontes, tipografia e breakpoints
    └── components/
        ├── Header.astro        folha de rosto: nome, função, links
        ├── About.astro         seção 1, bio e foto
        ├── ProjectIndex.astro  sumário (coluna fixa; gaveta ☰ em telas menores)
        ├── ProjectList.astro   seção 2, projetos por categoria
        └── Chat.astro          assistente: POST /chat com streaming SSE e fontes citadas
```

## Identidade visual

Estilo "caderno de pesquisa": o site é lido como um artigo técnico.

- **Cores** (variáveis em `global.css`): papel `#f5f1e8`, tinta `#1f1c18`, destaque tijolo `#9e3b24`.
  O destaque aparece só em links, números de seção e foco.
- **Fontes:** Newsreader no texto e IBM Plex Mono nos metadados, instaladas via `@fontsource`
  (servidas pelo próprio site, sem Google Fonts).
- **Seções numeradas** (1, 2, 2.1...) com a mesma numeração no sumário.
- **Chat** como uma ficha com cabeçalho escuro, a única parte do site com moldura.

## Layout responsivo

| Largura | Layout |
|---|---|
| acima de 1100px | 3 colunas: sumário, conteúdo, chat |
| 761px a 1100px | 2 colunas: conteúdo e chat; sumário vira gaveta pelo botão "☰ Sumário" no topo |
| até 760px | 1 coluna; chat vira barra fixa embaixo que abre em tela cheia |

## Chat

`Chat.astro` faz `POST /chat` e lê a resposta em streaming (`fetch` + `ReadableStream`, já que
`EventSource` só faz GET). Eventos da API:

- `token`: pedaço do texto da resposta;
- `done`: lista de fontes; os `[n]` viram links para o arquivo no GitHub e cada fonte tem "(ver projeto)";
- `error`: mensagem de erro.

O texto do LLM é inserido sempre como texto (nunca como HTML). O histórico enviado à API é
limitado às últimas 6 mensagens, igual ao limite do servidor.
