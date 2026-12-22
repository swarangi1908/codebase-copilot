import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("shows when everything is running", async () => {
  vi.stubGlobal("fetch", async () =>
    Response.json({ status: "ok", database: "ok", redis: "ok" }),
  );
  renderApp();
  expect(await screen.findByText("API, database and queue are running")).toBeTruthy();
});

test("names the part that is down", async () => {
  vi.stubGlobal("fetch", async () =>
    Response.json({ status: "degraded", database: "ok", redis: "unavailable" }, { status: 503 }),
  );
  renderApp();
  expect(await screen.findByText(/queue unavailable/)).toBeTruthy();
});

test("shows when the API is unreachable", async () => {
  vi.stubGlobal("fetch", async () => new Response("", { status: 502 }));
  renderApp();
  expect(await screen.findByText("API is not reachable")).toBeTruthy();
});
