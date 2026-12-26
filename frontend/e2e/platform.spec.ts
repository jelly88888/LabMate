import { expect, test, type Page } from "@playwright/test";
async function capture(p: Page, name: string) {
  await p.evaluate(() => document.fonts.ready.then(() => true));
  expect(
    await p
      .locator("main,.scroll")
      .evaluateAll((els) =>
        els.every((el) => el.scrollWidth <= el.clientWidth + 2),
      ),
  ).toBeTruthy();
  if (process.env.LABMATE_CAPTURE === "1")
    await p.screenshot({
      path: "../docs/screenshots/v3-" + name + ".png",
      animations: "disabled",
    });
}
test("从计划、调试和引用到 Word 副本", async ({ page: p }) => {
  await p.goto("/");
  await expect(p.locator(".recents .row").first()).toBeVisible();
  await capture(p, "home");
  await p.getByText("Native · 策略").click();
  await p.getByLabel("执行器").selectOption("langgraph");
  await p.getByLabel("决策策略").selectOption("plan");
  await p.getByText("应用选项").click();
  await p.getByLabel("选择课程").selectOption("mcu");
  await p
    .getByLabel("实验任务")
    .fill("检查单片机实验九的程序与实测记录，按教师要求生成实验报告。");
  await p
    .getByLabel("选择文件", { exact: true })
    .setInputFiles(
      ["教师要求.md", "main.c", "实验截图.png", "运行记录.txt"].map(
        (n) => ".vite/fixtures/" + n,
      ),
    );
  await p.getByRole("button", { name: "发送任务" }).click();
  await expect(p.locator(".agent")).toContainText("已完成", { timeout: 45000 });
  await p.getByRole("button", { name: "Agent 调试器" }).click();
  await expect(p.getByRole("dialog")).toContainText("langgraph");
  await expect(p.getByRole("dialog")).toContainText("revise_plan");
  await capture(p, "agent");
  await p.keyboard.press("Escape");
  await p.getByRole("button", { name: "Word", exact: true }).click();
  await p.getByText("生成 Word 副本", { exact: true }).click();
  await expect(p.getByText("下载 Word 副本")).toBeVisible();
  await capture(p, "word");
  const download = p.waitForEvent("download");
  await p.getByText("下载 Word 副本").click();
  expect((await download).suggestedFilename()).toMatch(/docx$/);
  await p.goto("/media");
  await p.getByLabel("课程", { exact: true }).selectOption("mcu");
  await p.getByLabel("实验编号", { exact: true }).fill("09");
  await expect(p.getByText("本地 OCR", { exact: true })).toBeVisible();
  await expect(p.locator("main img").first()).toBeVisible();
  await capture(p, "media");
});
test("检索实验室、记忆和协议检查", async ({ page: p }) => {
  await p.goto("/rag");
  await p.getByLabel("课程", { exact: true }).selectOption("dsp");
  await p.getByLabel("教学样例").check();
  await p.getByLabel("检索问题").fill("FFT 采样率与频率间隔");
  await p.getByRole("button", { name: "本地检索" }).click();
  await expect(p.getByText(/命中 [1-9]/).first()).toBeVisible();
  await capture(p, "rag");
  await p.goto("/memory");
  await p.getByText("新增记忆", { exact: true }).click();
  await p.getByLabel("记忆主题").fill("程序清单位置");
  await p
    .getByLabel("记忆内容")
    .fill("实验代码放在教师模板指定的章节中，保留源文件名。");
  await p.getByText("保存记忆").click();
  await p.getByRole("button", { name: "确认", exact: true }).first().click();
  await expect(p.locator(".memoryRow").first()).toContainText("已确认");
  await capture(p, "memory");
  await p.goto("/settings");
  await p.getByText("Mock 协议自检").click();
  await expect(p.getByText("原生工具 · 通过")).toBeVisible();
});
test("运行小批量离线评测并展示指标", async ({ page: p }) => {
  await p.goto("/bench");
  await p.getByLabel("样本上限").fill("3");
  await p.getByText("开始评测").click();
  await expect(p.getByText("样本与失败分析")).toBeVisible({ timeout: 50000 });
  await capture(p, "bench");
});
