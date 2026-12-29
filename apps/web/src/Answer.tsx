import { createContext, memo, useContext, type ComponentProps } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { CodeRange } from "./api";
import { linkCitations, parseCitation } from "./citations";

interface Selection {
  selected: CodeRange | null;
  onOpen: (range: CodeRange) => void;
}

const SelectionContext = createContext<Selection>({ selected: null, onOpen: () => undefined });

export function Answer({ text, selected, onOpen }: { text: string } & Selection) {
  return (
    <div className="answer mt-3">
      <SelectionContext.Provider value={{ selected, onOpen }}>
        <CitedMarkdown text={text} />
      </SelectionContext.Provider>
    </div>
  );
}

// These stay outside the component: a new `components` object on every render would rebuild each
// button while the answer streams, losing clicks and keyboard focus.
const PLUGINS = [remarkGfm];
const COMPONENTS = { a: AnswerLink };
// The text can echo a stranger's repo, so it may not load images from anywhere.
const DISALLOWED = ["img"];

const CitedMarkdown = memo(function CitedMarkdown({ text }: { text: string }) {
  return (
    <Markdown remarkPlugins={PLUGINS} disallowedElements={DISALLOWED} components={COMPONENTS}>
      {linkCitations(text)}
    </Markdown>
  );
});

function AnswerLink({ href, children }: ComponentProps<"a">) {
  const { selected, onOpen } = useContext(SelectionContext);
  const range = parseCitation(href);
  if (!range) {
    return (
      <a href={href} target="_blank" rel="noreferrer">
        {children}
      </a>
    );
  }
  const current =
    selected?.path === range.path &&
    selected.start_line === range.start_line &&
    selected.end_line === range.end_line;
  return (
    <button
      type="button"
      onClick={() => onOpen(range)}
      aria-pressed={current}
      title={`${range.path}, lines ${range.start_line}\u2013${range.end_line}`}
      className={`citation ${current ? "bg-mark" : "bg-mark/40 hover:bg-mark"}`}
    >
      {children}
    </button>
  );
}
