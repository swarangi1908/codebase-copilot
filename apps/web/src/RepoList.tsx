import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { addRepo, reindexRepo, type RepoWithJob } from "./api";
import { isActive, repoHref } from "./repos";

interface Props {
  repos: RepoWithJob[];
  demo: boolean;
}

export function RepoList({ repos, demo }: Props) {
  return (
    <main className="mx-auto w-full max-w-3xl px-4 py-12 sm:px-6 sm:py-20">
      <h1 className="text-4xl leading-tight font-bold tracking-tight text-balance sm:text-5xl sm:leading-tight">
        Ask a codebase a question. See{" "}
        <span className="bg-linear-to-t from-mark from-45% to-transparent to-45%">the lines</span> that
        answer it.
      </h1>
      {demo ? (
        <p className="mt-6 max-w-xl text-lg text-slate-600">
          This demo answers questions about the repositories below. Pick one to start.
        </p>
      ) : (
        <AddRepo />
      )}
      <h2 className="mt-14 text-xl font-bold tracking-tight">Repositories</h2>
      {repos.length === 0 ? (
        <p className="mt-3 text-slate-600">
          {demo ? "Nothing is indexed yet." : "Nothing here yet. Add a small public repository to try it."}
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-slate-200 border-y border-slate-200">
          {repos.map((item) => (
            <RepoRow key={item.repo.id} item={item} demo={demo} />
          ))}
        </ul>
      )}
    </main>
  );
}

function AddRepo() {
  const [url, setUrl] = useState("");
  const client = useQueryClient();
  const add = useMutation({
    mutationFn: addRepo,
    onSuccess: () => {
      setUrl("");
      return client.invalidateQueries({ queryKey: ["repos"] });
    },
  });
  return (
    <form
      className="mt-8"
      onSubmit={(event) => {
        event.preventDefault();
        add.mutate(url);
      }}
    >
      <label htmlFor="repo-url" className="font-semibold">
        Public GitHub repository
      </label>
      <div className="mt-2 flex flex-col gap-2 sm:flex-row">
        <input
          id="repo-url"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          placeholder="https://github.com/pallets/itsdangerous"
          autoComplete="off"
          spellCheck={false}
          required
          className="field flex-1"
        />
        <button type="submit" disabled={add.isPending} className="button">
          {add.isPending ? "Adding…" : "Add repository"}
        </button>
      </div>
      {add.isError && (
        <p role="alert" className="mt-2 text-red-800">
          {add.error.message}
        </p>
      )}
    </form>
  );
}

function RepoRow({ item, demo }: { item: RepoWithJob; demo: boolean }) {
  const { repo, latest_job: job } = item;
  const client = useQueryClient();
  const reindex = useMutation({
    mutationFn: () => reindexRepo(repo.id),
    onSettled: () => client.invalidateQueries({ queryKey: ["repos"] }),
  });
  const active = isActive(item);
  const problem = reindex.error?.message ?? (job?.status === "failed" ? job.error : null);
  return (
    <li className="py-4">
      <div className="flex items-center gap-4">
        <div className="min-w-0 flex-1">
          {repo.status === "ready" ? (
            <a
              href={repoHref(repo.id)}
              className="text-lg font-semibold break-words underline-offset-4 hover:underline"
            >
              {repo.name}
            </a>
          ) : (
            <span className="text-lg font-semibold break-words">{repo.name}</span>
          )}
          {!active && repo.status === "ready" && (
            <p className="text-sm text-slate-600">
              {job ? `${job.files_total} files at ` : "Commit "}
              <span className="font-mono">{repo.last_commit_sha?.slice(0, 7)}</span>
              {!repo.embedding_model && ", without semantic search"}
            </p>
          )}
        </div>
        {!demo && !active && (
          <button
            type="button"
            onClick={() => reindex.mutate()}
            disabled={reindex.isPending}
            className="shrink-0 rounded-lg px-3 py-2 text-sm font-semibold hover:bg-slate-100"
          >
            {repo.status === "ready" ? "Update" : "Try again"}
          </button>
        )}
      </div>
      {active && job && (
        <div className="mt-2">
          <progress
            aria-label={`Indexing ${repo.name}`}
            max={job.files_total || 1}
            value={job.files_total ? job.files_done : undefined}
            className="h-2 w-full"
          />
          <p className="text-sm text-slate-600">
            {job.status === "queued"
              ? "Waiting to start"
              : job.files_total
                ? `Indexed ${job.files_done} of ${job.files_total} files`
                : "Downloading the repository"}
          </p>
        </div>
      )}
      {!active && problem && (
        <p role="alert" className="mt-1 text-sm text-red-800">
          {problem}
        </p>
      )}
    </li>
  );
}
