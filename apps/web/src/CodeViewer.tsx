import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import { fetchFile, type CodeRange } from "./api";
import { plainLines } from "./tokens";

interface Props {
  repoId: string;
  repoUrl: string;
  commit: string | null;
  range: CodeRange;
  onClose: () => void;
}

export function CodeViewer({ repoId, repoUrl, commit, range, onClose }: Props) {
  const { path, start_line: start, end_line: end } = range;
  const file = useQuery({
    queryKey: ["file", repoId, commit, path],
    queryFn: () => fetchFile(repoId, path),
    staleTime: Infinity,
  });
  const coloured = useQuery({
    queryKey: ["highlight", repoId, commit, path],
    queryFn: async () => {
      const { highlight } = await import("./highlight"); // large, so only fetched when needed
      return highlight(file.data!.content, file.data!.language);
    },
    enabled: file.isSuccess,
    staleTime: Infinity,
  });
  const content = file.data?.content;
  // Show the text at once, and add colour when it is ready.
  const lines = useMemo(
    () => coloured.data ?? (content === undefined ? [] : plainLines(content)),
    [coloured.data, content],
  );

  const scroller = useRef<HTMLDivElement>(null);
  const loaded = lines.length > 0;
  useEffect(() => {
    const box = scroller.current;
    const first = box?.querySelector<HTMLElement>(`[data-line="${start}"]`);
    if (box && first) box.scrollTop = first.offsetTop - box.clientHeight / 4;
  }, [loaded, path, start, end]);

  const lineLabel = start === end ? `line ${start}` : `lines ${start}\u2013${end}`;
  const source = `${repoUrl}/blob/${commit ?? "HEAD"}/${path
    .split("/")
    .map(encodeURIComponent)
    .join("/")}#L${start}-L${end}`;
  return (
    <section aria-label="Code viewer" className="flex h-full min-h-0 flex-col bg-code text-slate-200">
      <header className="flex items-center gap-3 border-b border-white/10 px-4 py-2 text-sm">
        <div className="min-w-0 flex-1">
          <p className="truncate font-mono" title={path}>
            {path}
          </p>
          <p className="text-slate-400">{lineLabel}</p>
        </div>
        <a
          href={source}
          target="_blank"
          rel="noreferrer"
          className="shrink-0 rounded px-2 py-1 text-slate-300 underline-offset-4 hover:underline"
        >
          View on GitHub
        </a>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close code viewer"
          className="shrink-0 rounded px-3 py-1 text-lg hover:bg-white/10"
        >
          ×
        </button>
      </header>
      {file.isPending && <p className="p-4 text-slate-400">Loading…</p>}
      {file.isError && (
        <p role="alert" className="p-4">
          {file.error.message}
        </p>
      )}
      <div ref={scroller} tabIndex={0} className="relative min-h-0 flex-1 overflow-auto py-3">
        <pre className="w-max min-w-full font-mono text-[13px] leading-5">
          {lines.map((tokens, index) => {
            const number = index + 1;
            const cited = number >= start && number <= end;
            return (
              <div
                key={number}
                data-line={number}
                data-cited={cited || undefined}
                className={`flex pr-6 ${cited ? "bg-mark/20" : ""}`}
              >
                <span
                  aria-hidden
                  className={`w-14 shrink-0 pr-4 text-right select-none ${
                    cited ? "border-l-4 border-mark text-mark" : "border-l-4 border-transparent text-slate-500"
                  }`}
                >
                  {number}
                </span>
                <code>
                  {tokens.map((token, i) => (
                    <span key={i} style={{ color: token.color }}>
                      {token.content}
                    </span>
                  ))}
                  {"\n"}
                </code>
              </div>
            );
          })}
        </pre>
      </div>
    </section>
  );
}
