import { expect, test } from "@playwright/test";
import { book, person } from "./helpers";

const answer = async (page: import("@playwright/test").Page, cue: string, words: string) => {
  await expect(page.locator(".said").last()).toContainText(cue);
  await page.getByLabel("Type instead of talking").fill(words);
  await page.getByRole("button", { name: "Send" }).click();
};

test("a search leads to a haggle, an order and a refund", async ({ browser }) => {
  const page = await person(browser);
  await book(page);
  await expect(page.getByText("The job: Deep clean of an apartment")).toBeVisible();
  await page.getByRole("button", { name: "Cancel this order" }).click();
  await page.getByLabel("Reason").fill("Found a mop");
  await page.getByRole("button", { name: /Cancel and refund/ }).click();
  await expect(page.getByText("Cancelled and refunded")).toBeVisible();
  await page.getByRole("link", { name: "Back to my search" }).click();
  await expect(page.locator(".orders li")).toContainText("Cancelled and refunded");
});

test("results show who is in budget, who is just over, and who is simulated", async ({ browser }) => {
  const page = await person(browser, 390);
  await page.goto("/#/services");
  await page.getByLabel("What do you need done?").fill("deep clean for 130");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByText("In your budget")).toBeVisible();
  await expect(page.getByText("Just over, but worth a haggle")).toBeVisible();
  await expect(page.getByText("$10 over your budget")).toBeVisible();
  expect(await page.getByText("Simulated provider").count()).toBe(await page.locator(".tag").count());
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("a real customer and provider find each other", async ({ browser }) => {
  const [provider, customer] = [await person(browser), await person(browser)];
  await provider.goto("/#/offer");
  await provider.fill("[name=title]", "Piano lessons");
  await provider.fill("[name=price]", "80");
  await provider.fill("[name=floor]", "95");
  await provider.fill("[name=name]", "Pat");
  await provider.fill("[name=contact]", "pat's studio, 5 Oak St");
  await provider.getByText("Put me in the marketplace").click();
  await expect(provider.getByText("can't be more than your usual price")).toBeVisible();
  await provider.fill("[name=floor]", "60");
  await provider.getByText("Put me in the marketplace").click();
  await expect(provider.getByText("Customers looking for this")).toBeVisible();

  await customer.goto("/#/services");
  await customer.getByLabel("What do you need done?").fill("piano lessons under 75");
  await customer.getByRole("button", { name: "Search" }).click();
  await expect(customer.locator(".tag")).toContainText("Pat");
  await customer.getByText("Set up my agent").click();
  await customer.fill("[name=name]", "Kim");
  await customer.getByText("Hands-off.").click();
  await customer.getByText("Save and see who fits").click();
  await customer.getByText("Start with the best match").click();
  await expect(customer.getByRole("heading", { name: /Deal at/ })).toBeVisible();
  await expect(customer.getByText("Reach them at pat's studio")).toBeVisible();

  await expect(provider.locator(".orders li")).toContainText("Kim", { timeout: 15_000 });
  await provider.locator(".orders a").click();
  await provider.getByRole("button", { name: "Cancel this order" }).click();
  await provider.getByRole("button", { name: "Cancel it" }).click();
  await expect(customer.getByText("The provider cancelled it")).toBeVisible();
  await expect(customer.getByRole("button", { name: "Try the next provider" })).toBeVisible();
});

test("the whole thing works by voice", async ({ browser }) => {
  const page = await person(browser);
  await page.goto("/#/services");
  await page.getByText("Do it by voice").click();
  await answer(page, "What service do you need", "a deep clean on a weekday in Pittsburgh for under 170");
  await answer(page, "must include", "no");
  await answer(page, "what name", "Kim");
  await answer(page, "Right?", "yes");
  await answer(page, "Shall I haggle with them", "yes");
  await expect(page.locator(".said").last()).toContainText("Do you accept");
  // A yes that comes sooner than a person could react doesn't count.
  await page.waitForTimeout(900);
  await answer(page, "o you accept", "yes");
  await expect(page.locator(".said").last()).toContainText("Your order code is");
  await page.getByRole("link", { name: "Open your page" }).click();
  await expect(page.locator(".orders li")).toContainText("Agreed");
});
