import { expect, test } from "vitest";
import { readEvents } from "./api";
import { linkCitations, parseCitation } from "./citations";

test("reads events however the network splits them", async () => {
  const bytes = new TextEncoder().encode(
    'event: token\ndata: {"text": "caf\u00e9\\n\\n"}\n\nevent: reset\ndata: {}\n\n',
  );
  for (const size of [1, 7, bytes.length]) {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (let i = 0; i < bytes.length; i += size) controller.enqueue(bytes.slice(i, i + size));
        controller.close();
      },
    });
    const events = [];
    for await (const event of readEvents(body)) events.push(event);
    expect(events).toEqual([{ type: "token", text: "caf\u00e9\n\n" }, { type: "reset" }]);
  }
});

test.each(["src/app.py", "app/[id]/page.tsx", "app/(home)/a b.ts".replace(" ", "_"), "Dockerfile"])(
  "citations of %s survive the trip through Markdown",
  (path) => {
    const linked = linkCitations(`See [${path}:3-12].`);
    const href = /\]\((#cite=[^)]*)\)\.$/.exec(linked)?.[1];
    expect(parseCitation(href)).toEqual({ path, start_line: 3, end_line: 12 });
  },
);

test("leaves other brackets and links alone", () => {
  const text = "list[str], [link](https://x.com/a:80) and [1:2]";
  expect(linkCitations(text)).toBe(text);
  expect(parseCitation("https://x.com")).toBeNull();
});
