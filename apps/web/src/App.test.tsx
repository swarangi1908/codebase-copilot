import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";

const repo = {
  id: "11111111-1111-1111-1111-111111111111",
  url: "https://github.com/demo/app",
  name: "demo/app",
  last_commit_sha: "abcdef123456",
  status: "ready",
  embedding_model: "m",
};
const doneJob = { status: "done", files_total: 2, files_done: 2, error: null };
const CODE = "import os\n\ndef greet():\n    return 'hi'\n";

let routes: Record<string, () => Response>;
let sent: { path: string; body: unknown }[];

const sse = (...events: [string, object][]) =>
  new Response(events.map(([n, d]) => `event: ${n}\ndata: ${JSON.stringify(d)}\n\n`).join(""));

beforeEach(() => {
  sent = [];
  routes = {
    "/api/config": () => Response.json({ demo: false, can_ask: true }),
    "/api/repos": () => Response.json([{ repo, latest_job: doneJob }]),
    [`/api/repos/${repo.id}/files`]: () =>
      Response.json({ path: "src/app.py", language: "python", content: CODE }),
  };
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0]!;
    if (init?.body) sent.push({ path, body: JSON.parse(init.body as string) });
    return routes[path]?.() ?? Response.json({ detail: "Not found" }, { status: 404 });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

function renderApp(hash = "") {
  window.location.hash = hash;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
}

async function askQuestion(question: string) {
  fireEvent.change(await screen.findByLabelText("Your question"), { target: { value: question } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
}

test("shows indexing progress, and why adding a repo failed", async () => {
  const job = { status: "running", files_total: 40, files_done: 10, error: null };
  routes["/api/repos"] = () =>
    Response.json([{ repo: { ...repo, status: "indexing" }, latest_job: job }]);
  renderApp();
  expect(await screen.findByText("Indexed 10 of 40 files")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "demo/app" })).toBeNull();

  routes["/api/repos"] = () => Response.json({ detail: "Enter a GitHub URL" }, { status: 422 });
  fireEvent.change(screen.getByLabelText("Public GitHub repository"), { target: { value: "x" } });
  fireEvent.click(screen.getByRole("button", { name: "Add repository" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Enter a GitHub URL");
});

test("a demo cannot add or update repos", async () => {
  routes["/api/config"] = () => Response.json({ demo: true, can_ask: true });
  renderApp();
  expect(await screen.findByRole("link", { name: "demo/app" })).toBeTruthy();
  expect(screen.queryByLabelText("Public GitHub repository")).toBeNull();
  expect(screen.queryByRole("button", { name: "Update" })).toBeNull();
});

test("streams an answer, and a citation opens the code with its lines marked", async () => {
  routes[`/api/repos/${repo.id}/ask`] = () =>
    sse(
      ["start", { conversation_id: "c1" }],
      ["token", { text: "Let me look." }],
      ["reset", {}],
      ["tool", { name: "find_callers", arguments: { name: "greet" } }],
      ["token", { text: "It says hi " }],
      ["done", { text: "It says **hi** [src/app.py:3-4].", citations: [], removed_citations: 0 }],
    );
  renderApp(`#/repos/${repo.id}`);
  await askQuestion("What does greet do?");
  const citation = await screen.findByRole("button", { name: "app.py:3-4" });
  expect(screen.getByText("Found callers of greet")).toBeTruthy();
  expect(screen.queryByText(/Let me look/)).toBeNull();

  fireEvent.click(citation);
  await waitFor(() => expect(document.querySelectorAll("[data-cited]")).toHaveLength(2));
  expect(document.querySelector("[data-cited]")!.textContent).toContain("def greet():");

  await askQuestion("And then?");
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1]!.body).toEqual({ question: "And then?", conversation_id: "c1" });
});

test("an answer cannot load images from a stranger's repo", async () => {
  const text = "![x](https://evil.example/pixel.png) Done.";
  routes[`/api/repos/${repo.id}/ask`] = () =>
    sse(["done", { text, citations: [], removed_citations: 0 }]);
  renderApp(`#/repos/${repo.id}`);
  await askQuestion("Hi?");
  await screen.findByText(/Done\./);
  expect(document.querySelector("img")).toBeNull();
});

test("a failed answer says why and can be asked again", async () => {
  routes[`/api/repos/${repo.id}/ask`] = () => sse(["error", { message: "Gemini is busy" }]);
  renderApp(`#/repos/${repo.id}`);
  await askQuestion("Hi?");
  expect((await screen.findByRole("alert")).textContent).toContain("Gemini is busy");
  fireEvent.click(screen.getByRole("button", { name: "Ask again" }));
  await waitFor(() => expect(sent).toHaveLength(2));
});

test("symbol search opens the definition", async () => {
  const found = { name: "greet", kind: "function", parent: null, signature: "def greet()" };
  routes[`/api/repos/${repo.id}/symbols`] = () =>
    Response.json([{ ...found, path: "src/app.py", start_line: 3, end_line: 4 }]);
  renderApp(`#/repos/${repo.id}`);
  fireEvent.change(await screen.findByRole("searchbox"), { target: { value: "gre" } });
  fireEvent.click(await screen.findByRole("button", { name: /greet/ }));
  expect(await screen.findByText("lines 3\u20134")).toBeTruthy();
});

test("offers a retry when the server is unreachable", async () => {
  routes = {};
  renderApp();
  expect(await screen.findByText("The server is not answering.")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
});
