// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The parts foldout from the keyboard (bhn-bcunu): a bulk button that disables itself once used must not drop focus to
// the body, where Escape would clear the selection instead of closing the foldout.

import { expect, type Page, test } from "@playwright/test";
import { type Site, startSite } from "./site";

let site: Site;
test.beforeAll(async () => {
  site = await startSite("lamp");
});
test.afterAll(async () => {
  await site.close();
});

async function openFold(page: Page): Promise<void> {
  await page.goto(`${site.url}?version=0.2.0&compare=none&tab=parts`);
  await expect(page.locator("#views")).not.toHaveAttribute("aria-busy", "true");
  await page.locator("#parts-fold-toggle").click();
  await expect(page.locator("#parts-fold")).toBeVisible();
}

const focusedKey = (page: Page): Promise<string | null> =>
  page.evaluate(() => (document.activeElement as HTMLElement | null)?.dataset.key ?? null);

test("a bulk button that disables itself hands focus to the next enabled one, and Escape then closes the foldout", async ({
  page,
}) => {
  await openFold(page);
  const selectAll = page.locator('[data-key="fold:select-all"]');
  await selectAll.focus();
  await page.keyboard.press("Enter");
  await expect(selectAll).toBeDisabled();
  // Focus stays in the foldout, on the opposite action, not on the body.
  await expect.poll(() => focusedKey(page)).toBe("fold:clear");
  const count = await page.locator("#parts-fold li.fold-row").count();
  await expect(page.locator("#panel-body .selected-count")).toHaveText(`${count} selected`);
  // Escape closes the foldout, returns focus to its toggle and leaves the selection as it is.
  await page.keyboard.press("Escape");
  await expect(page.locator("#parts-fold")).toHaveCount(0);
  await expect(page.locator("#parts-fold-toggle")).toBeFocused();
  await expect(page.locator("#panel-body .selected-count")).toHaveText(`${count} selected`);
});

test("Hide all hands focus to Show all, and Clear hands it to a button that is still enabled", async ({ page }) => {
  await openFold(page);
  await page.locator('[data-key="fold:hide-all"]').focus();
  await page.keyboard.press("Enter");
  await expect(page.locator('[data-key="fold:hide-all"]')).toBeDisabled();
  // Hide all is last in the group, so focus goes back to the nearest enabled button before it.
  await expect.poll(() => focusedKey(page)).toBe("fold:show-all");
  await page.locator('[data-key="fold:select-all"]').click();
  await page.locator('[data-key="fold:clear"]').focus();
  await page.keyboard.press("Enter");
  await expect(page.locator('[data-key="fold:clear"]')).toBeDisabled();
  const key = await focusedKey(page);
  expect(key).toMatch(/^fold:/);
  await expect(page.locator(`[data-key="${key}"]`)).toBeEnabled();
});
