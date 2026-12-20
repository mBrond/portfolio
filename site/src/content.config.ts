import { defineCollection } from "astro:content";
import { file, glob } from "astro/loaders";
import { z } from "astro/zod";
import { load } from "js-yaml";

// Mesma fonte de dados do RAG: o site e o chat nunca se contradizem.
const projects = defineCollection({
  // O inventory.yaml guarda a lista na chave "projects"; cada item precisa de um "id".
  // "order" guarda a posição no arquivo, para o site manter a ordem que você escolheu.
  loader: file("../rag-data/inventory.yaml", {
    parser: (text) =>
      (load(text) as any).projects.map((p: any, i: number) => ({ id: p.slug, order: i, ...p })),
  }),
  schema: z.object({
    slug: z.string(),
    title: z.string(),
    section: z.string(),
    order: z.number(),
    one_liner: z.string().optional(),
    repo: z.string().nullable().optional(),
    repos: z.array(z.string()).optional(),
    demo: z.string().optional(),
    links: z.record(z.string(), z.string()).optional(),
  }),
});

// Um summary.md por pasta de projeto (o _template fica de fora).
const summaries = defineCollection({
  loader: glob({
    base: "../rag-data/projects",
    pattern: "[!_]*/summary.md",
    generateId: ({ entry }) => entry.split("/")[0],
  }),
});

export const collections = { projects, summaries };
