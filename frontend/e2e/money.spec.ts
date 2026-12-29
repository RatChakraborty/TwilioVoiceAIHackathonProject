import { expect, test } from "@playwright/test";
import { cents, dollars } from "../src/api";

test("typed dollars become whole cents", () => {
  const good: [string, number][] = [
    ["230", 23_000],
    ["$1,250.50", 125_050],
    [" 19.9 ", 1_990],
    ["0.29", 29],
    ["1.15", 115],
  ];
  for (const [text, value] of good) expect(cents(text), text).toBe(value);
  for (const text of ["", "abc", "-5", "1.234", "1e5", "12345678", "5 dollars"])
    expect(cents(text), text).toBeNull();
});

test("cents are shown as people write them", () => {
  expect(dollars(23_000)).toBe("$230");
  expect(dollars(19_416)).toBe("$194.16");
  expect(dollars(125_050)).toBe("$1,250.50");
});
