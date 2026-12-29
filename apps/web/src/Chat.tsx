import { useEffect, useRef, useState } from "react";
import { Answer } from "./Answer";
import { ask, type CodeRange } from "./api";

interface Turn {
  question: string;
  text: string;
  steps: string[];
  state: "working" | "done" | "stopped" | "failed";
  error?: string;
}

interface Props {
  repoId: string;
  canAsk: boolean;
  selected: CodeRange | null;
  onOpen: (range: CodeRange) => void;
}

const EXAMPLES = [
  "What does this project do, and where should I start reading?",
  "What are the main classes, and how do they work together?",
  "How are errors handled?",
];

function describeStep(name: string, args: Record<string, unknown>): string {
  const value = (key: string) => String(args[key] ?? "");
  switch (name) {
    case "search_code":
      return `Searched for “${value("query")}”`;
    case "get_symbol":
      return `Looked up ${value("name")}`;
    case "read_file":
      return `Read ${value("path")}`;
    case "find_callers":
      return `Found callers of ${value("name")}`;
    case "list_dir":
      return `Listed ${value("path") || "the root folder"}`;
    default:
      return name;
  }
}

export function Chat({ repoId, canAsk, selected, onOpen }: Props) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const conversation = useRef<string | null>(null);
  const running = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const busy = turns.at(-1)?.state === "working";

  useEffect(() => () => running.current?.abort(), []);
  useEffect(() => {
    // Follow the answer as it grows, unless the reader has scrolled up.
    const box = scroller.current;
    if (box && following.current) box.scrollTop = box.scrollHeight;
  }, [turns]);

  function updateLast(change: (turn: Turn) => Partial<Turn>) {
    setTurns((all) => all.map((t, i) => (i === all.length - 1 ? { ...t, ...change(t) } : t)));
  }

  async function submit(question: string) {
    if (!question.trim() || busy) return;
    const controller = new AbortController();
    running.current = controller;
    following.current = true;
    setDraft("");
    setTurns((all) => [...all, { question: question.trim(), text: "", steps: [], state: "working" }]);
    try {
      for await (const event of ask(repoId, question.trim(), conversation.current, controller.signal)) {
        if (event.type === "start") conversation.current = event.conversation_id;
        else if (event.type === "token") updateLast((t) => ({ text: t.text + event.text }));
        else if (event.type === "reset") updateLast(() => ({ text: "" }));
        else if (event.type === "tool")
          updateLast((t) => ({ steps: [...t.steps, describeStep(event.name, event.arguments)] }));
        else if (event.type === "done") updateLast(() => ({ text: event.text, state: "done" }));
        else updateLast(() => ({ state: "failed", error: event.message }));
      }
      updateLast((t) =>
        t.state === "working" ? { state: "failed", error: "The connection was lost. Try again." } : {},
      );
    } catch (error) {
      if (controller.signal.aborted) updateLast(() => ({ state: "stopped" }));
      else
        updateLast(() => ({
          state: "failed",
          error: error instanceof Error ? error.message : "Something went wrong",
        }));
    }
  }

  return (
    <section aria-label="Chat" className="flex h-full min-h-0 flex-col">
      <div
        ref={scroller}
        onScroll={(event) => {
          const box = event.currentTarget;
          following.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
        }}
        className="min-h-0 flex-1 overflow-auto px-4 py-6 sm:px-6"
      >
        <div className="mx-auto max-w-2xl space-y-10">
          {turns.length === 0 && (
            <div>
              <h2 className="text-2xl font-bold tracking-tight">What do you want to know?</h2>
              <p className="mt-2 text-slate-600">
                Every answer links to the lines of code it came from.
              </p>
              {canAsk ? (
                <ul className="mt-6 space-y-2">
                  {EXAMPLES.map((example) => (
                    <li key={example}>
                      <button
                        type="button"
                        onClick={() => void submit(example)}
                        className="w-full rounded-lg border border-slate-300 px-4 py-3 text-left hover:border-ink hover:bg-slate-50"
                      >
                        {example}
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-6 rounded-lg bg-mark/40 px-4 py-3">
                  To ask questions, add GEMINI_API_KEY to the .env file and restart. Symbol search works
                  without it.
                </p>
              )}
            </div>
          )}
          {turns.map((turn, index) => (
            <article key={index}>
              <h2 className="text-xl leading-snug font-bold tracking-tight">{turn.question}</h2>
              {turn.steps.length > 0 && (
                <ul className="mt-3 space-y-1 text-sm text-slate-600">
                  {turn.steps.map((step, i) => (
                    <li key={i}>{step}</li>
                  ))}
                </ul>
              )}
              {turn.text && <Answer text={turn.text} selected={selected} onOpen={onOpen} />}
              {turn.state === "working" && !turn.text && (
                <p role="status" className="mt-3 animate-pulse text-slate-600">
                  Reading the code…
                </p>
              )}
              {turn.state === "stopped" && <p className="mt-3 text-sm text-slate-600">Stopped.</p>}
              {turn.state === "failed" && (
                <div role="alert" className="mt-3 rounded-lg bg-red-50 px-4 py-3 text-red-900">
                  {turn.error}{" "}
                  {index === turns.length - 1 && (
                    <button
                      type="button"
                      onClick={() => void submit(turn.question)}
                      className="font-semibold underline underline-offset-4"
                    >
                      Ask again
                    </button>
                  )}
                </div>
              )}
            </article>
          ))}
        </div>
      </div>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit(draft);
        }}
        className="border-t border-slate-200 px-4 py-3 sm:px-6"
      >
        <div className="mx-auto flex max-w-2xl items-end gap-2">
          <textarea
            id="question"
            aria-label="Your question"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                void submit(draft);
              }
            }}
            maxLength={2000}
            rows={1}
            disabled={!canAsk}
            placeholder={turns.length ? "Ask a follow-up question" : "Ask about this code"}
            className="field field-sizing-content max-h-40 flex-1 resize-none"
          />
          {busy ? (
            <button type="button" onClick={() => running.current?.abort()} className="button">
              Stop
            </button>
          ) : (
            <button type="submit" disabled={!canAsk || !draft.trim()} className="button">
              Ask
            </button>
          )}
        </div>
      </form>
    </section>
  );
}
