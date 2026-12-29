import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { fetchSymbols, type CodeRange } from "./api";

interface Props {
  repoId: string;
  onOpen: (range: CodeRange) => void;
}

export function SymbolSearch({ repoId, onOpen }: Props) {
  const [name, setName] = useState("");
  const wanted = useDeferredValue(name.trim());
  const results = useQuery({
    queryKey: ["symbols", repoId, wanted],
    queryFn: () => fetchSymbols(repoId, wanted),
    enabled: wanted.length > 0,
    placeholderData: keepPreviousData,
  });
  const found = wanted ? results.data : undefined;

  function open(range: CodeRange) {
    onOpen(range);
    setName("");
  }

  return (
    <div role="search" className="relative">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (found?.[0]) open(found[0]);
        }}
      >
        <input
          type="search"
          id="symbol-search"
          value={name}
          onChange={(event) => setName(event.target.value)}
          onKeyDown={(event) => event.key === "Escape" && setName("")}
          placeholder="Find a function or class"
          aria-label="Find a function or class"
          autoComplete="off"
          spellCheck={false}
          className="field w-full"
        />
      </form>
      {found && (
        <div className="absolute inset-x-0 top-full z-20 mt-1 max-h-96 overflow-auto rounded-lg border border-slate-200 bg-white shadow-lg">
          {found.length === 0 && (
            <p className="px-4 py-3 text-sm text-slate-600">No function or class matches “{wanted}”.</p>
          )}
          <ul>
            {found.map((symbol) => (
              <li key={`${symbol.path}:${symbol.start_line}:${symbol.name}`}>
                <button
                  type="button"
                  onClick={() => open(symbol)}
                  className="block w-full px-4 py-2 text-left hover:bg-slate-100 focus-visible:bg-slate-100"
                >
                  <span className="block truncate font-mono text-sm font-semibold">
                    {symbol.parent ? `${symbol.parent}.${symbol.name}` : symbol.name}
                  </span>
                  <span className="block truncate text-sm text-slate-600">
                    {symbol.kind} in {symbol.path}:{symbol.start_line}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
