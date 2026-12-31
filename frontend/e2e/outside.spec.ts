import { expect, type Page, test } from "@playwright/test";
import { person } from "./helpers";

const PLACES = [
  { id: "ChIJplace0001", name: "Pipe Pros", kind: "Plumber", address: "1 Main St, Pittsburgh, PA", url: "https://maps.google.com/?cid=1" },
  { id: "ChIJplace0002", name: "Drain Kings", kind: "", address: "2 Oak St, Pittsburgh, PA", url: "https://maps.google.com/?cid=2" },
];
const ITEMS = [
  { title: "Trek road bike, 54 cm", price_minor: 18000, shipping_minor: 2000, condition: "Used", number: "110000000001", url: "https://www.ebay.com/itm/110000000001" },
  { title: "Steel road bike", price_minor: 9950, shipping_minor: null, condition: "", number: "110000000002", url: "https://www.ebay.com/itm/110000000002" },
];

/** Turns both searches on, with answers of our own in place of Google's and eBay's. */
async function connected(page: Page) {
  const asked: Record<string, unknown>[] = [];
  await page.route("**/api/config", async (route) => {
    const config = await (await route.fetch()).json();
    await route.fulfill({ json: { ...config, places: true, items: true, items_are_tests: false } });
  });
  await page.route("**/api/outside/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = route.request().postDataJSON();
    asked.push({ path, ...body });
    if (path.endsWith("/number")) return route.fulfill({ json: { number: "+14125550142" } });
    if (path.endsWith("/items")) return route.fulfill({ json: { items: ITEMS } });
    const needs_area = !body.area && !/Pittsburgh/.test(body.text);
    return route.fulfill({ json: { places: needs_area ? [] : PLACES, needs_area } });
  });
  return asked;
}
const search = async (page: Page, words: string) => {
  await page.locator(".search input").fill(words);
  await page.getByRole("button", { name: "Search" }).click();
};

test("local businesses come after our own, credited to Google", async ({ browser }) => {
  const page = await person(browser, 390);
  const asked = await connected(page);
  await page.goto("/#/services");
  await search(page, "deep clean for 150");
  await page.getByLabel(/Add a city/).fill("Pittsburgh");
  await page.getByRole("button", { name: "Look nearby" }).click();
  const list = page.getByRole("region", { name: "Local businesses from Google Maps" });
  await expect(list.getByText("Google Maps", { exact: true })).toHaveAttribute("translate", "no");
  await expect(list).toContainText("haven't joined Hagglebot");
  await expect(list.getByRole("button", { name: /haggle/i })).toHaveCount(0);
  const [ours, theirs] = [await page.locator(".tags").last().boundingBox(), await list.boundingBox()];
  expect(theirs?.y ?? 0).toBeGreaterThan((ours?.y ?? 0) + (ours?.height ?? 0) - 1);
  // A number is only looked up for the business somebody wants.
  expect(asked.filter((a) => String(a.path).endsWith("/number"))).toHaveLength(0);
  await list.getByRole("button", { name: "Show number" }).first().click();
  await expect(list.getByRole("link", { name: "+14125550142" })).toHaveAttribute("href", "tel:+14125550142");
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("eBay's listings are never mixed with anything else", async ({ browser }) => {
  const page = await person(browser);
  await connected(page);
  await page.goto("/#/services");
  await search(page, "buy a used road bike under 300");
  const list = page.getByRole("region", { name: "Listings from eBay" });
  await expect(list).toContainText("$180");
  await expect(list.getByRole("link", { name: /View on eBay/ }).first()).toHaveAttribute("href", ITEMS[0].url);
  await expect(page.locator(".tag")).toHaveCount(0);
  await expect(page.getByRole("region", { name: /Google/ })).toHaveCount(0);
  await expect(page.getByText("Set up my agent")).toHaveCount(0);
  await page.getByText("Hire someone").click();
  await expect(list).toHaveCount(0);
  // Prices from eBay may not help anyone set one.
  await page.goto("/#/new");
  await expect(page.getByText(/eBay/)).toHaveCount(0);
});

test("an outside search that fails leaves our own results alone", async ({ browser }) => {
  const page = await person(browser);
  await connected(page);
  await page.route("**/api/outside/places", (route) =>
    route.fulfill({ status: 409, json: { detail: "Google Maps isn't answering right now. Please try again later." } }),
  );
  await page.goto("/#/services");
  await search(page, "deep clean in Pittsburgh for 150");
  await expect(page.getByText("Google Maps isn't answering")).toBeVisible();
  await expect(page.locator(".tag").first()).toBeVisible();
});

test("without keys the page is about our own marketplace only", async ({ page }) => {
  await page.goto("/#/services");
  await search(page, "deep clean for 150");
  await expect(page.locator(".tag").first()).toBeVisible();
  await expect(page.getByText(/Google|eBay|Buy something/)).toHaveCount(0);
});

test("results appear on the page while the phone reads them", async ({ browser }) => {
  const page = await person(browser);
  await page.goto("/#/services");
  await page.getByText("Do it by voice").click();
  const said = page.locator(".said").last();
  await expect(said).toContainText("Say browse");
  await page.getByLabel("Type instead of talking").fill("browse deep cleaning in Pittsburgh");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(said).toContainText("I can haggle with");
  await expect(page.locator(".tag").first()).toContainText("Simulated provider");
});

test("the privacy page names everyone who gets data", async ({ browser }) => {
  const page = await person(browser);
  await connected(page);
  await page.goto("/");
  await page.getByRole("link", { name: "Privacy and terms" }).click();
  for (const name of ["Twilio", "Stripe", "Google Maps", "eBay"])
    await expect(page.locator("main").getByText(name).first()).toBeVisible();
});

test("the next one on a call is never the first one", async ({ browser }) => {
  const page = await person(browser);
  await page.goto("/#/services");
  await page.getByText("Do it by voice").click();
  const said = page.locator(".said").last();
  const say = async (words: string) => {
    await page.getByLabel("Type instead of talking").fill(words);
    await page.getByRole("button", { name: "Send" }).click();
  };
  await expect(said).toContainText("Say browse");
  await say("browse deep cleaning in Pittsburgh");
  await expect(said).toContainText("I can haggle with");
  await say("the next one");
  await expect(said).toContainText("Number 2");
});

test("a search that fails can be tried again, and a missing number is explained", async ({ browser }) => {
  const page = await person(browser);
  await connected(page);
  await page.route("**/api/outside/items", (route) =>
    route.fulfill({ status: 409, json: { detail: "eBay isn't answering right now. Please try again later." } }),
  );
  await page.route("**/api/outside/places/number", (route) => route.fulfill({ json: { number: "" } }));
  await page.goto("/#/services");
  await search(page, "buy a road bike");
  await expect(page.getByRole("alert")).toContainText("eBay isn't answering");
  await page.getByText("Hire someone").click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await search(page, "deep clean in Pittsburgh for 150");
  await page.getByRole("button", { name: "Show number" }).first().click();
  await expect(page.getByText("No number listed")).toBeVisible();
});
