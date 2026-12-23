// Caminhos e endereços que mudam entre o desenvolvimento e a publicação.

/** Caminho de um arquivo de public/, respeitando a subpasta do site (ex.: /portfolio/ no GitHub Pages). */
export function asset(path: string): string {
  const base = import.meta.env.BASE_URL.replace(/\/?$/, "/");
  return base + path.replace(/^\//, "");
}

/**
 * Endereço da API do chat. Em desenvolvimento usa o uvicorn local por padrão.
 * No build de produção só existe se PUBLIC_API_URL for definida; sem ela, o chat fica escondido.
 */
export const apiUrl: string | undefined =
  import.meta.env.PUBLIC_API_URL || (import.meta.env.DEV ? "http://localhost:8000" : undefined);
