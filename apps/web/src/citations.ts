import type { CodeRange } from "./api";

const CITATION = /\[([^\s`]+?):(\d+)-(\d+)\]/g;
const PREFIX = "#cite=";

/** Turn the API's checked [path:start-end] citations into links that parseCitation can read. */
export function linkCitations(markdown: string): string {
  return markdown.replace(CITATION, (_, path: string, start: string, end: string) => {
    const lines = start === end ? start : `${start}-${end}`;
    const name = (path.split("/").pop() ?? path).replace(/[[\]_*]/g, "\\$&");
    // Parentheses would end the Markdown link early, and encodeURIComponent leaves them alone.
    const target = encodeURIComponent(`${path}:${start}-${end}`)
      .replaceAll("(", "%28")
      .replaceAll(")", "%29");
    return `[${name}:${lines}](${PREFIX}${target})`;
  });
}

export function parseCitation(href: string | undefined): CodeRange | null {
  if (!href?.startsWith(PREFIX)) return null;
  const match = /^(.*):(\d+)-(\d+)$/.exec(decodeURIComponent(href.slice(PREFIX.length)));
  if (!match?.[1]) return null;
  return { path: match[1], start_line: Number(match[2]), end_line: Number(match[3]) };
}
