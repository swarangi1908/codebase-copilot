// Empty when the web server passes /api on to the API; set when the API has its own address.
const BASE: string = import.meta.env.VITE_API_URL ?? "";

export interface Job {
  status: "queued" | "running" | "done" | "failed";
  files_total: number;
  files_done: number;
  error: string | null;
}

export interface Repo {
  id: string;
  url: string;
  name: string;
  last_commit_sha: string | null;
  status: "pending" | "indexing" | "cloned" | "ready" | "failed";
  embedding_model: string | null;
}

export interface RepoWithJob {
  repo: Repo;
  latest_job: Job | null;
}

export interface Config {
  demo: boolean;
  can_ask: boolean;
}

export interface CodeRange {
  path: string;
  start_line: number;
  end_line: number;
}

export interface CodeSymbol extends CodeRange {
  name: string;
  kind: string;
  parent: string | null;
  signature: string;
}

export interface CodeFile {
  path: string;
  language: string;
  content: string;
}

export type AskEvent =
  | { type: "start"; conversation_id: string }
  | { type: "tool"; name: string; arguments: Record<string, unknown> }
  | { type: "token"; text: string }
  | { type: "reset" }
  | { type: "done"; text: string; citations: CodeRange[]; removed_citations: number }
  | { type: "error"; message: string };

async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(BASE + path, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new Error("Could not reach the server", { cause: error });
  }
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const detail = body && typeof body === "object" && "detail" in body ? body.detail : null;
    throw new Error(
      typeof detail === "string" ? detail : `The server returned an error (${response.status})`,
    );
  }
  return response;
}

async function getJson<T>(path: string): Promise<T> {
  return (await (await request(path)).json()) as T;
}

function post(path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  return request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
    signal,
  });
}

export const fetchConfig = () => getJson<Config>("/api/config");
export const fetchRepos = () => getJson<RepoWithJob[]>("/api/repos");
export const fetchFile = (repoId: string, path: string) =>
  getJson<CodeFile>(`/api/repos/${repoId}/files?path=${encodeURIComponent(path)}`);
export const fetchSymbols = (repoId: string, name: string) =>
  getJson<CodeSymbol[]>(`/api/repos/${repoId}/symbols?name=${encodeURIComponent(name)}`);

export async function addRepo(url: string): Promise<RepoWithJob> {
  return (await (await post("/api/repos", { url })).json()) as RepoWithJob;
}

export async function reindexRepo(id: string): Promise<RepoWithJob> {
  return (await (await post(`/api/repos/${id}/reindex`)).json()) as RepoWithJob;
}

export async function* ask(
  repoId: string,
  question: string,
  conversationId: string | null,
  signal: AbortSignal,
): AsyncGenerator<AskEvent> {
  const response = await post(
    `/api/repos/${repoId}/ask`,
    { question, conversation_id: conversationId },
    signal,
  );
  if (response.body) yield* readEvents(response.body);
}

/** Parse server-sent events, wherever the network happened to cut them. */
export async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<AskEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const type = /^event: (.*)$/m.exec(block)?.[1];
        const data = /^data: (.*)$/m.exec(block)?.[1];
        if (type && data) yield { type, ...(JSON.parse(data) as object) } as AskEvent;
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined);
  }
}
