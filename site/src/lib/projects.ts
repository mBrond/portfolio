import { getCollection, type CollectionEntry } from "astro:content";

export type Project = CollectionEntry<"projects">;

// Nomes legíveis das seções do inventory.yaml, na ordem em que aparecem no site.
export const SECTIONS: Record<string, string> = {
  backend_web: "Backend e Web",
  ai_ml: "IA, Machine Learning e Ciência de Dados",
  networks: "Redes de Computadores",
  hydrology: "Software de Pesquisa: Hidrologia e Dados Ambientais",
  compilers_algorithms: "Compiladores, Algoritmos e Sistemas",
  hackathons_hardware: "Hackathons e Hardware",
  research: "Pesquisa",
};

export interface Section {
  key: string;
  name: string;
  projects: Project[];
}

/** Projetos agrupados por seção, na ordem do inventário. */
export async function getSections(): Promise<Section[]> {
  const all = (await getCollection("projects")).sort((a, b) => a.data.order - b.data.order);
  const keys = [...Object.keys(SECTIONS), ...new Set(all.map((p) => p.data.section))];
  return [...new Set(keys)]
    .map((key) => ({
      key,
      name: SECTIONS[key] ?? key,
      projects: all.filter((p) => p.data.section === key),
    }))
    .filter((s) => s.projects.length > 0);
}

/** Links de código de um projeto (zero, um ou vários repositórios). */
export function repoLinks(p: Project): { label: string; href: string }[] {
  const repos = p.data.repos ?? (p.data.repo ? [p.data.repo] : []);
  return repos.map((r) => ({
    label: repos.length > 1 ? r.split("/")[1] : "GitHub",
    href: `https://github.com/${r}`,
  }));
}
