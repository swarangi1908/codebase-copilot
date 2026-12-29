import { useQuery } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import { fetchConfig, fetchRepos } from "./api";
import { RepoList } from "./RepoList";
import { RepoPage } from "./RepoPage";
import { isActive, repoFromHash } from "./repos";

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

export function App() {
  const openId = repoFromHash(useSyncExternalStore(subscribe, () => window.location.hash));
  const config = useQuery({ queryKey: ["config"], queryFn: fetchConfig, staleTime: Infinity });
  const repos = useQuery({
    queryKey: ["repos"],
    queryFn: fetchRepos,
    // Only poll while there is progress to show.
    refetchInterval: (query) => (query.state.data?.some(isActive) ? 1500 : false),
  });
  const open = repos.data?.find(({ repo }) => repo.id === openId)?.repo;

  let page;
  if (config.data && repos.data) {
    if (open) page = <RepoPage key={open.id} repo={open} canAsk={config.data.can_ask} />;
    else if (openId) page = <Notice text="That repository is not here." />;
    else page = <RepoList repos={repos.data} demo={config.data.demo} />;
  } else if (config.isError || repos.isError) {
    page = (
      <Notice
        text="The server is not answering."
        onRetry={() => void Promise.all([config.refetch(), repos.refetch()])}
      />
    );
  } else {
    page = <Loading />;
  }

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center justify-between border-b border-slate-200 px-4 py-3 sm:px-6">
        <a href="#/" className="font-bold tracking-tight">
          Codebase Copilot
        </a>
        <a
          href="https://github.com/swarangi1908/codebase-copilot"
          target="_blank"
          rel="noreferrer"
          className="text-sm underline-offset-4 hover:underline"
        >
          Source code
        </a>
      </header>
      {open ? page : <div className="min-h-0 flex-1 overflow-auto">{page}</div>}
    </div>
  );
}

function Loading() {
  return (
    <div role="status" className="px-4 py-20 text-center">
      <p className="text-slate-600">Loading…</p>
      {/* The free host puts the server to sleep, so explain a long wait once it is long. */}
      <p className="appear-late mt-2 text-slate-600">
        The server is waking up. This can take about a minute.
      </p>
    </div>
  );
}

function Notice({ text, onRetry }: { text: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="px-4 py-20 text-center">
      <p className="text-lg">{text}</p>
      {onRetry ? (
        <button type="button" onClick={onRetry} className="button mt-4">
          Try again
        </button>
      ) : (
        <a href="#/" className="mt-4 inline-block font-semibold underline underline-offset-4">
          See all repositories
        </a>
      )}
    </div>
  );
}
