import { test, expect } from "@playwright/test";

test("health and login shell load", async ({ page, request }) => {
  const health = await request.get(process.env.CITRAMAC_BASE_URL + "/healthz");
  expect(health.ok()).toBeTruthy();

  await page.goto(process.env.CITRAMAC_BASE_URL + "/");
  await expect(page).toHaveTitle(/Citramac|CITRAMAC|Login/i);
});
