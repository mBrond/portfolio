# Base de dados do RAG do portfólio

Esta pasta é a fonte única de verdade para o chatbot. Tudo que o RAG sabe vem daqui
(ou de um repositório do GitHub apontado daqui). O site também vai ler destes arquivos.

## Estrutura

```
rag-data/
├── README.md              ← este arquivo (o esquema)
├── inventory.yaml         ← todos os repositórios: entra ou não, de onde vem o código
├── profile/
│   ├── bio.md             ← quem você é, em texto corrido (1ª pessoa)
│   ├── timeline.yaml      ← formação, trabalhos, prêmios, eventos (com datas)
│   └── links.yaml         ← GitHub, LinkedIn, Lattes, e-mail público etc.
└── projects/
    ├── _template/         ← copie para criar um projeto novo
    │   ├── project.yaml   ← metadados estruturados
    │   ├── summary.md     ← narrativa: problema, solução, seu papel, resultado
    │   └── code/          ← SÓ para projetos sem código público: coloque os arquivos aqui
    └── <slug>/            ← um diretório por projeto incluído
```

## Três tipos de fonte

| Tipo | Quando usar | O que o indexador lê |
|---|---|---|
| `github` | repositório público | README + código do repo (clonado na hora de indexar) |
| `local` | código que não está público | pasta `projects/<slug>/code/` |
| `none` | projeto sem código (pesquisa, estágio, evento) | só `project.yaml` + `summary.md` |

Em todos os casos o `summary.md` é obrigatório: é ele que responde bem a perguntas
de recrutador ("o que ele fez nesse projeto?"), enquanto o código responde perguntas
técnicas ("como ele implementou o hash?").

## Como os dados viram pedaços (chunks) no RAG

Cada pedaço indexado carrega metadados para o chat poder **citar a fonte**:

```yaml
project: hybridSorts
kind: summary | readme | code | notebook | profile | timeline
path: src/sort.c          # quando for código
lines: [40, 92]
url: https://github.com/mBrond/hybridSorts/blob/main/src/sort.c#L40-L92
tags: [c, algoritmos, disciplina]
```

Regras de divisão:
- **Markdown** (summary, README, bio): por seção (`##`), ~300 a 800 tokens.
- **Código**: por função/classe (tree-sitter), com o caminho do arquivo no topo do pedaço.
- **Notebooks**: células markdown + código, sem as saídas (gráficos e tabelas grandes ficam de fora).
- **Ignorados sempre**: datasets, binários, imagens, `node_modules`, `venv`, lockfiles,
  arquivos gerados, e qualquer coisa que pareça segredo (`.env`, chaves).
- Por projeto, um pedaço extra "cartão do projeto" gerado de `project.yaml`, para
  perguntas amplas ("quais projetos ele fez em Python?") funcionarem bem.

## Privacidade

Só entra o que você colocar aqui ou marcar `include: true`. Nada de dados pessoais
que você não queira que um visitante leia: assuma que tudo nesta pasta pode ser
repetido pelo chat.
