import { expect, test } from "@playwright/test";
import { accept, closeHandsOff, person, sell } from "./helpers";

test("two people listen in, one whispers, and both say yes", async ({ browser }) => {
  const [seller, buyer, screen] = [
    await person(browser),
    await person(browser),
    await person(browser),
  ];
  const link = await sell(seller);
  // Odd amounts, so a round number on the chart is never mistaken for a leak.
  await seller.fill("[name=limit]", "181.37");
  await seller.getByRole("button", { name: "Brief my agent" }).click();
  await seller.getByText("Pick up here").click();
  await accept(buyer, link);
  await buyer.fill("[name=limit]", "236.41");
  await buyer.getByRole("button", { name: "Brief my agent" }).click();
  await expect(buyer.getByText("Your agent is briefed")).toBeVisible();
  const watch = await buyer.locator('a[href^="#/deal/"]').getAttribute("href");
  await screen.goto(`/${watch}`);
  await buyer.getByText("Pick up here").click();

  await expect(screen.locator(".transcript li").nth(1)).toBeVisible();
  await buyer.getByRole("button", { name: "Hold firm" }).click();
  await expect(buyer.locator(".said", { hasText: "Holding firm" })).toBeVisible();
  for (const page of [seller, buyer]) {
    const yes = page.locator(".quick").getByRole("button", { name: "Yes", exact: true });
    await expect(yes).toBeVisible({ timeout: 45_000 });
  }
  // The room ignores a yes that comes before the question has been read out.
  for (const page of [seller, buyer]) {
    const yes = page.locator(".quick").getByRole("button", { name: "Yes", exact: true });
    await expect(async () => {
      if (await yes.isVisible()) await yes.click();
      await expect(
        page.locator(".result").or(page.getByText("Waiting for the other side")).first(),
      ).toBeVisible({ timeout: 2_000 });
    }).toPass({ timeout: 25_000 });
  }
  for (const page of [seller, buyer, screen])
    await expect(page.locator(".result h2")).toContainText("Deal at $");

  // Nobody else hears the whisper or sees the limit.
  for (const page of [seller, screen]) {
    await expect(page.getByText("Holding firm")).toHaveCount(0);
    expect(await page.content()).not.toContain("236.41");
  }
  expect(await buyer.content()).not.toContain("181.37");
  expect(await screen.content()).not.toContain("181.37");
});

test("the handoff code pays the seller", async ({ browser }) => {
  const { seller, buyer } = await closeHandsOff(browser, "none");
  await buyer.getByRole("button", { name: /^Pay .* with a test card/ }).click();
  const code = await buyer.locator(".code.big").innerText();
  await seller.getByText("Set up my payout account").click();
  await expect(seller.getByText("Your payout account is ready")).toBeVisible();
  await seller.fill("[name=code]", code === "1234" ? "4321" : "1234");
  await seller.getByText("Confirm handoff").click();
  await expect(seller.getByText("That code doesn't match")).toBeVisible();
  await seller.fill("[name=code]", code);
  await seller.getByText("Confirm handoff").click();
  await expect(seller.getByText("was sent to your payout account")).toBeVisible();
  await expect(buyer.getByText("Handed over")).toBeVisible();
});

test("a reported problem ends in a refund", async ({ browser }) => {
  const { seller, buyer } = await closeHandsOff(browser, "test_card");
  await buyer.getByText("Something's wrong").click();
  await buyer.fill("[name=note]", "One leg is broken");
  await buyer.getByText("Report it").click();
  await expect(seller.getByText("One leg is broken")).toBeVisible();
  await seller.getByRole("button", { name: "Cancel the deal" }).click();
  await seller.getByRole("button", { name: /Cancel and refund/ }).click();
  await expect(buyer.getByText("is going back")).toBeVisible();
});
