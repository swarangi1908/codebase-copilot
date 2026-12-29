import { useState } from "react";
import type { CodeRange, Repo } from "./api";
import { Chat } from "./Chat";
import { CodeViewer } from "./CodeViewer";
import { SymbolSearch } from "./SymbolSearch";

export function RepoPage({ repo, canAsk }: { repo: Repo; canAsk: boolean }) {
  const [range, setRange] = useState<CodeRange | null>(null);
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-col gap-3 border-b border-slate-200 px-4 py-3 sm:flex-row sm:items-center sm:px-6">
        <h1 className="min-w-0 flex-1 truncate text-lg font-bold">{repo.name}</h1>
        <div className="sm:w-80">
          <SymbolSearch repoId={repo.id} onOpen={setRange} />
        </div>
      </div>
      <div className="relative flex min-h-0 flex-1">
        <div className="min-w-0 flex-1">
          <Chat repoId={repo.id} canAsk={canAsk} selected={range} onOpen={setRange} />
        </div>
        {range && (
          // Beside the chat on a wide screen, over it on a narrow one.
          <div className="absolute inset-0 z-10 lg:static lg:w-1/2">
            <CodeViewer
              repoId={repo.id}
              repoUrl={repo.url}
              commit={repo.last_commit_sha}
              range={range}
              onClose={() => setRange(null)}
            />
          </div>
        )}
      </div>
    </div>
  );
}
