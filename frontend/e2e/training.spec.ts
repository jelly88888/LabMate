import { test, expect } from "@playwright/test";
test("训练监控的选组、同题对比及失败过滤", async ({ page }) => {
  const sample = {
    passed: true,
    advantage: 1,
    reward: 1,
    reason: "completed",
    turns: [["list_materials"], ["inspect_code", "read_evidence"]],
  };
  const group = {
    index: 1,
    mean: 0.5,
    loss: -0.15,
    kl: 0.03,
    updates: 2,
    delta: 0.0002,
    passed: 1,
    tokens: 9,
    task: "lab64-dsp-00-complete",
    samples: [
      sample,
      { ...sample, passed: false, reason: "failed", advantage: -1, reward: 0 },
    ],
  };
  await page.route("**/api/training/grpo", (route) =>
    route.fulfill({
      json: [
        {
          id: "a".repeat(32),
          version: "r2",
          k: 2,
          lr: 0.0001,
          total: 2,
          before: { count: 6, passed: 4, mean: 0.7 },
          after: null,
          groups: [
            group,
            {
              ...group,
              index: 2,
              updates: 0,
              passed: 2,
              mean: 1,
              samples: [sample, sample],
            },
          ],
        },
      ],
    }),
  );
  await page.goto("/");
  await page.getByRole("link", { name: "训练监控" }).click();
  await page.waitForURL("**/training");
  await page.reload();
  await expect(page.getByText(/同组奖励相同/)).toBeVisible();
  await page.getByRole("button", { name: "第 1 组" }).click();
  await page.getByText("轨迹 1", { exact: true }).click();
  await expect(
    page.getByText("inspect_code + read_evidence").first(),
  ).toBeVisible();
  await page.getByLabel("只看未通过").check();
  await expect(page.locator(".grpo details")).toHaveCount(1);
  await expect(page.locator(".grpo summary")).toContainText("轨迹 2");
  await page.setViewportSize({ width: 780, height: 850 });
  expect(
    await page
      .locator(".grpo")
      .evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
  ).toBeTruthy();
});
