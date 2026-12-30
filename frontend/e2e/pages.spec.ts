import { expect, test } from "@playwright/test";
import { book, person, sell } from "./helpers";

test("practice starts from the home page", async ({ browser }) => {
  const page = await person(browser);
  await page.goto("/");
  await page.getByRole("button", { name: "Send my agent" }).first().click();
  await page.getByText("Pick up here").click();
  await expect(page.locator(".said").first()).toContainText("the most you'd pay");
});

test("the home page explains how an agent argues", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("How your agent knows what to argue")).toBeVisible();
  await expect(page.getByText("If the other person has no agent")).toBeVisible();
});

test("mistakes are explained and nothing is lost", async ({ browser }) => {
  const page = await person(browser);
  await sell(page);
  await page.fill("[name=name]", "Sam");
  await page.fill("[name=limit]", "a lot");
  await page.getByRole("button", { name: "Brief my agent" }).click();
  await expect(page.getByText("Enter your limit in dollars")).toBeVisible();
  await page.fill("[name=limit]", "300");
  await page.getByRole("button", { name: "Brief my agent" }).click();
  await expect(page.getByText("can't be more than the asking price")).toBeVisible();
  await expect(page.locator("[name=name]")).toHaveValue("Sam");
});

test("a wrong link says so", async ({ page }) => {
  await page.goto("/#/me/not-a-real-link");
  await expect(page.getByText("This link doesn't match a deal.")).toBeVisible();
});

test("a server that doesn't answer is reported", async ({ page }) => {
  await page.route("**/api/config", (route) => route.abort());
  await page.goto("/");
  await expect(page.getByText("The server isn't answering")).toBeVisible();
});

test("offers can be read without the chart", async ({ browser }) => {
  const page = await person(browser);
  await book(page);
  await page.getByText("Show offers as a table").click();
  expect(await page.locator(".chart tbody tr").count()).toBeGreaterThan(1);
  await page.getByRole("application", { name: /offers\. Use the arrow keys/ }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.locator(".tip")).toContainText("turn 1");
});
