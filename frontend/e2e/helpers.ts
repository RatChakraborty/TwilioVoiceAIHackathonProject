import { type Browser, type Page, expect } from "@playwright/test";

/** One person with their own browser. Lines are read aloud six times faster than in real life. */
export async function person(browser: Browser, width = 1200): Promise<Page> {
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  await context.addInitScript(() => {
    const real = window.setTimeout;
    window.setTimeout = ((run: TimerHandler, ms = 0, ...rest: unknown[]) =>
      real(run, ms > 400 ? ms / 6 : ms, ...rest)) as typeof window.setTimeout;
  });
  const page = await context.newPage();
  page.on("pageerror", (error) => {
    throw error;
  });
  return page;
}

/** Lists a desk for $250. Returns the buyer's link. */
export async function sell(seller: Page): Promise<string> {
  await seller.goto("/#/new");
  await seller.fill("[name=title]", "Oak desk");
  await seller.fill("[name=asking]", "250");
  await seller.getByText("Create the deal").click();
  const link = await seller.locator(".copy input").inputValue();
  await seller.getByText("Go to my page").click();
  return link;
}

/** The buyer opens the one-time link and lands on a page of their own. */
export async function accept(buyer: Page, link: string) {
  await buyer.goto(link);
  await buyer.getByRole("button", { name: "Open my private page" }).click();
}

/** Both sides brief their agents in hands-off mode, and the agents close a deal. */
export async function closeHandsOff(browser: Browser, payment: "test_card" | "none") {
  const [seller, buyer] = [await person(browser), await person(browser)];
  const link = await sell(seller);
  await seller.fill("[name=limit]", "180");
  await seller.getByText("Hands-off mode").click();
  await seller.getByText("Let my agent handle it").click();
  await accept(buyer, link);
  await buyer.fill("[name=limit]", "235");
  await buyer.selectOption("[name=payment]", payment);
  await buyer.getByText("Hands-off mode").click();
  await buyer.getByText("Let my agent handle it").click();
  for (const page of [seller, buyer]) await expect(page.getByText("Finish the handoff")).toBeVisible();
  return { seller, buyer };
}

/** Searches for a cleaner and lets a hands-off agent close a deal with a simulated provider. */
export async function book(page: Page) {
  await page.goto("/#/services");
  await page.getByLabel("What do you need done?").fill("deep clean of an apartment for 170");
  await page.getByRole("button", { name: "Search" }).click();
  await page.getByRole("button", { name: "Haggle with them" }).first().click();
  await expect(page.locator("[name=budget]")).toHaveValue("170");
  await page.fill("[name=name]", "Kim");
  await page.getByText("Hands-off.").click();
  await page.getByRole("button", { name: "Start haggling" }).click();
  await expect(page.getByRole("heading", { name: /Deal at/ })).toBeVisible();
}
