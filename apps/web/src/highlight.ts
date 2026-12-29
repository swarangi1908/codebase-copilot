import { createHighlighterCore, type HighlighterCore, type LanguageInput } from "shiki/core";
import { createJavaScriptRegexEngine } from "shiki/engine/javascript";
import { plainLines, type Token } from "./tokens";

const THEME = "github-dark";
const MAX_CHARS = 200_000; // beyond this, colouring is slow enough to freeze the page

// Each grammar is its own download, fetched the first time it is needed.
const LANGUAGES: Record<string, LanguageInput> = {
  python: () => import("shiki/langs/python.mjs"),
  typescript: () => import("shiki/langs/typescript.mjs"),
  tsx: () => import("shiki/langs/tsx.mjs"),
  javascript: () => import("shiki/langs/jsx.mjs"),
  markdown: () => import("shiki/langs/markdown.mjs"),
  rst: () => import("shiki/langs/rst.mjs"),
  toml: () => import("shiki/langs/toml.mjs"),
  yaml: () => import("shiki/langs/yaml.mjs"),
  json: () => import("shiki/langs/json.mjs"),
  ini: () => import("shiki/langs/ini.mjs"),
  sql: () => import("shiki/langs/sql.mjs"),
  shell: () => import("shiki/langs/shellscript.mjs"),
  html: () => import("shiki/langs/html.mjs"),
  css: () => import("shiki/langs/css.mjs"),
  dockerfile: () => import("shiki/langs/docker.mjs"),
  makefile: () => import("shiki/langs/make.mjs"),
};
const GRAMMAR_NAMES: Record<string, string> = {
  javascript: "jsx",
  shell: "shellscript",
  dockerfile: "docker",
  makefile: "make",
};

let highlighter: Promise<HighlighterCore> | undefined;

/** Coloured tokens for each line. */
export async function highlight(code: string, language: string): Promise<Token[][]> {
  const grammar = LANGUAGES[language];
  if (!grammar || code.length > MAX_CHARS) return plainLines(code);
  highlighter ??= createHighlighterCore({
    themes: [import("shiki/themes/github-dark.mjs")],
    engine: createJavaScriptRegexEngine({ forgiving: true }),
  });
  const shiki = await highlighter;
  await shiki.loadLanguage(grammar);
  const lang = GRAMMAR_NAMES[language] ?? language;
  return shiki.codeToTokensBase(code, { lang, theme: THEME });
}
