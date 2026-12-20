// @ts-check
import { defineConfig } from 'astro/config';

// https://astro.build/config
export default defineConfig({
  // O rag-data/ fica fora de site/. Sem isto, o servidor de desenvolvimento bloqueia a leitura.
  vite: { server: { fs: { allow: [".."] } } },
});
