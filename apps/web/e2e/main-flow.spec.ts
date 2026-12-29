import { expect, test } from "@playwright/test";

const REPO = "pallets/itsdangerous";

test("add a repo, find a symbol, ask a question and open its citation", async ({ page }) => {
  // Everything is real except the model, which needs a key and never says the same thing twice.
  await page.route("**/ask", (route) =>
    route.fulfill({
      contentType: "text/event-stream",
      body: [
        'event: start\ndata: {"conversation_id": "x"}\n\n',
        'event: done\ndata: {"text": "It encodes text [src/itsdangerous/encoding.py:11-17].",',
        ' "citations": [], "removed_citations": 0}\n\n',
      ].join(""),
    }),
  );

  // Without a key, as in GitHub Actions, the app would switch the question box off.
  await page.route("**/api/config", (route) =>
    route.fulfill({ json: { demo: false, can_ask: true } }),
  );

  await page.goto("/");
  await page.getByLabel("Public GitHub repository").fill(`https://github.com/${REPO}`);
  await page.getByRole("button", { name: "Add repository" }).click();
  await page.getByRole("link", { name: REPO }).click();

  await page.getByRole("searchbox").fill("want_byt");
  await page.getByRole("button", { name: /want_bytes function in src/ }).click();
  const viewer = page.getByRole("region", { name: "Code viewer" });
  await expect(viewer.locator("[data-cited]").first()).toContainText("def want_bytes(");
  await viewer.getByRole("button", { name: "Close code viewer" }).click();

  await page.getByLabel("Your question").fill("What does want_bytes do?");
  await page.getByLabel("Your question").press("Enter");
  await page.getByRole("button", { name: "encoding.py:11-17" }).click();
  await expect(viewer.locator("[data-cited]")).toHaveCount(7);
  await expect(viewer.locator("[data-cited]").first()).toBeInViewport();
});
