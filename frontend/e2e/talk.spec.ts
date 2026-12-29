import { expect, type Page, test } from "@playwright/test";
import { accept, person, sell } from "./helpers";

const say = async (page: Page, words: string) => {
  await page.locator(".handset .copy input").fill(words);
  await page.locator(".handset").getByRole("button", { name: "Send" }).click();
};
const line = (page: Page, text: string | RegExp) => page.locator(".transcript li", { hasText: text });

test("you can haggle with the agent yourself", async ({ browser }) => {
  const page = await person(browser);
  await page.goto("/");
  await page.getByRole("button", { name: "Haggle it myself" }).first().click();
  await expect(page.getByText("You're doing the talking")).toBeVisible();
  await page.getByText("Pick up here").click();
  await expect(page.locator(".said").first()).toContainText("I'm an AI agent");
  await expect(line(page, /\$250/).first()).toBeVisible();
  await say(page, "does it have any stains?");
  await expect(line(page, "no stains").last()).toBeVisible();
  await say(page, "I'll give you two fifty for it on Saturday");
  const yes = page.locator(".quick").getByRole("button", { name: "Yes", exact: true });
  await expect(yes).toBeVisible({ timeout: 30_000 });
  await expect(async () => {
    if (await yes.isVisible()) await yes.click();
    await expect(page.locator(".result h2")).toContainText("Deal at $", { timeout: 2_000 });
  }).toPass({ timeout: 25_000 });
  await expect(page.locator(".transcript .person").first()).toContainText("You");
});

test("a buyer without an agent talks to the seller's agent, which argues with the seller's points", async ({
  browser,
}) => {
  const [seller, buyer] = [await person(browser), await person(browser, 390)];
  const link = await sell(seller);
  await seller.fill("[name=limit]", "181.37");
  await seller.fill("[name=say]", "I paid $900 for it\nIt was cleaned last month");
  await seller.fill("[name=keep]", "I'm moving to Boston on Sunday");
  await seller.getByRole("button", { name: "Brief my agent" }).click();
  await expect(seller.getByText("It will keep quiet")).toBeVisible();
  await seller.getByText("Pick up here").click();

  await accept(buyer, link);
  await buyer.getByRole("button", { name: "I'll do the talking" }).click();
  await buyer.getByText("Pick up here").click();
  await expect(line(buyer, /\$/).first()).toBeVisible({ timeout: 30_000 });
  await say(buyer, "why are you selling it?");
  await expect(line(buyer, "keep that private")).toBeVisible({ timeout: 30_000 });
  await expect(seller.locator(".yours").first()).toHaveText("Used your point");
  await expect(buyer.locator(".yours")).toHaveCount(0);
  await expect(line(seller, "keep that private").locator(".yours")).toHaveCount(0);

  // The seller hears the buyer, and what the seller whispers stays private.
  await expect(seller.locator(".said", { hasText: "why are you selling it?" })).toBeVisible();
  for (const secret of ["181.37", "Boston"]) expect(await buyer.content()).not.toContain(secret);
  const wide = await buyer.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  expect(wide).toBeLessThanOrEqual(0);
});

test("a point that would give the limit away is refused", async ({ browser }) => {
  const page = await person(browser);
  await sell(page);
  await page.fill("[name=limit]", "180");
  await page.fill("[name=say]", "I'd take 180 for it");
  await page.getByRole("button", { name: "Brief my agent" }).click();
  await expect(page.getByRole("alert")).toContainText("give away your limit");
});
