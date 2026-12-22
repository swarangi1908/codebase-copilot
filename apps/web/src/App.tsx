import { useQuery } from "@tanstack/react-query";
import { fetchHealth } from "./api";

export function App() {
  const health = useQuery({ queryKey: ["health"], queryFn: fetchHealth, refetchInterval: 10_000 });

  let status = "Checking the API…";
  if (health.isError) status = "API is not reachable";
  else if (health.data?.status === "ok") status = "API, database and queue are running";
  else if (health.data)
    status = `Degraded: database ${health.data.database}, queue ${health.data.redis}`;

  return (
    <main className="mx-auto max-w-2xl px-6 py-16 text-slate-900">
      <h1 className="text-3xl font-semibold">Codebase Copilot</h1>
      <p className="mt-2 text-slate-600">Ask questions about any GitHub repository.</p>
      <p role="status" className="mt-8 rounded border border-slate-200 px-4 py-3 text-sm">
        {status}
      </p>
    </main>
  );
}
