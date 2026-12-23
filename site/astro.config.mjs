// @ts-check
import { defineConfig } from 'astro/config';

// https://astro.build/config
export default defineConfig({
  // Endereço público e subpasta. Em desenvolvimento ficam vazios (site na raiz, localhost:4321).
  // No GitHub Pages o workflow define SITE_URL=https://mbrond.github.io e BASE_PATH=/portfolio.
  site: process.env.SITE_URL || undefined,
  base: process.env.BASE_PATH || "/",
  // O rag-data/ fica fora de site/. Sem isto, o servidor de desenvolvimento bloqueia a leitura.
  vite: { server: { fs: { allow: [".."] } } },
});
