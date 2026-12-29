export interface Token {
  content: string;
  color?: string;
}

/** Each line as one uncoloured token. */
export function plainLines(code: string): Token[][] {
  return code.split("\n").map((content) => [{ content }]);
}
