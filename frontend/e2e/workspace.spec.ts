import { expect, test, type Page } from "@playwright/test";

const widths = [
  [1920, 1080],
  [1536, 864],
  [1366, 768],
];
async function capture(page: Page, name: string) {
  await page.evaluate(() => document.fonts.ready.then(() => true));
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  expect(
    await page
      .locator("main,.scroll,.paper")
      .evaluateAll((els) =>
        els.every((el) => el.scrollWidth <= el.clientWidth + 2),
      ),
  ).toBeTruthy();
  if (process.env.LABMATE_CAPTURE === "1")
    await page.screenshot({
      path: "../docs/screenshots/" + name + ".png",
      animations: "disabled",
    });
}
const file = (s: string) => ".vite/fixtures/" + s;
const button = (p: Page, name: string) =>
  p.getByRole("button", { name, exact: true });
const go = (p: Page, name: string) =>
  p.getByRole("link", { name, exact: true }).click();
const upload = (p: Page) => p.getByLabel("选择文件", { exact: true });
function monitor(p: Page) {
  const errors: string[] = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  p.on("response", (r) => {
    if (r.status() >= 400) errors.push(r.status() + " " + r.url());
  });
  return errors;
}
test("首页、分辨率、主题与课程创建", async ({ page: p }) => {
  const errors = monitor(p);
  await p.goto("/");
  await expect(
    p.getByRole("heading", { name: "今天要完成什么实验？" }),
  ).toBeVisible();
  await expect(p.locator(".recents .row").first()).toBeVisible();
  for (const [width, height] of widths) {
    await p.setViewportSize({ width, height });
    await capture(p, "home-" + width);
  }
  await p.getByTitle("深色模式").click();
  await expect(p.locator(".shell.dark")).toBeVisible();
  await capture(p, "dark");
  await p.getByTitle("浅色模式").click();
  await go(p, "我的课程");
  await button(p, "新建课程").click();
  await p.getByLabel("课程编号").fill("physics");
  await p.getByLabel("课程名称").fill("大学物理");
  await button(p, "保存课程").click();
  await expect(p.getByRole("heading", { name: "大学物理" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("实验六材料、追问、恢复、引用、历史及课程隔离", async ({ page: p }) => {
  const errors = monitor(p);
  await p.goto("/");
  await p.getByLabel("选择课程").selectOption("mcu");
  await p
    .getByLabel("实验任务")
    .fill("帮我完成单片机实验六，核对老师要求，区分程序预期和实测现象。");
  await upload(p).setInputFiles(
    [
      "实验指导书.pdf",
      "教师要求.md",
      "定时器课件.pptx",
      "main.c",
      "实验截图.png",
    ].map(file),
  );
  await expect(p.getByLabel("分类 定时器课件.pptx")).toHaveValue("课件");
  await button(p, "发送任务").click();
  await expect(p.locator(".chatHead")).toContainText("实验 06");
  await expect(p.locator(".agent")).toContainText("待补充");
  await expect(p.locator(".result p")).toContainText(/现象|记录|实测/);
  const url = p.url();
  await expect(p.locator(".paper")).toContainText("报告草稿");
  for (const [width, height] of widths) {
    await p.setViewportSize({ width, height });
    await capture(p, "workspace-" + width);
  }
  await p.getByText("查看执行过程", { exact: false }).click();
  await button(p, "技术详情").click();
  await expect(p.locator(".timeline")).toContainText("list_materials");
  await capture(p, "trace");
  await button(p, "材料").click();
  for (const name of [
    "实验指导书.pdf",
    "定时器课件.pptx",
    "main.c",
    "实验截图.png",
  ])
    await expect(p.locator(".checks")).toContainText(name);
  await p.locator(".file button").filter({ hasText: "实验指导书.pdf" }).click();
  await expect(p.getByRole("dialog")).toContainText("Lab 6");
  await button(p, "关闭").click();
  await button(p, "要求").click();
  await expect(p.locator(".checks")).toContainText("未完成");
  await upload(p).setInputFiles(file("运行记录.txt"));
  await p.getByLabel("补充说明").fill("已补充开发板运行记录，请重新核查。");
  await button(p, "恢复任务").click();
  await expect(p.locator(".agent")).toHaveCount(2);
  expect(p.url()).toEqual(url);
  await expect(p.locator(".chatHead")).toContainText("已完成");
  await button(p, "报告草稿").click();
  await expect(p.locator(".paper")).toContainText("500 ms");
  await expect(p.getByLabel("报告版本").locator("option")).toHaveCount(2);
  await p.locator(".paper .citation").first().click();
  await expect(p.getByRole("dialog")).toContainText("证据来源");
  await capture(p, "evidence");
  await button(p, "关闭").click();
  await p.getByTitle("原文与预览").click();
  await expect(p.locator("pre.paper")).toContainText("##");
  await p.reload();
  await expect(p.locator(".paper")).toContainText("500 ms");
  await p.getByLabel("补充说明").fill("修正记录：实测 LED 持续常亮。");
  await button(p, "恢复任务").click();
  await expect(p.locator(".agent")).toHaveCount(3);
  await p
    .locator(".tabs button")
    .filter({ hasText: /冲突 1/ })
    .click();
  await expect(p.locator(".checks")).toContainText("常亮");
  expect(await p.locator(".checks .citation").count()).toBeGreaterThanOrEqual(
    2,
  );
  await p.getByLabel("报告版本").selectOption("1");
  await button(p, "报告草稿").click();
  await expect(p.locator(".paper")).toContainText("500 ms");
  await expect(p.locator(".paper")).not.toContainText("常亮");
  await go(p, "历史任务");
  await p.getByPlaceholder("搜索任务").fill("单片机实验六");
  await p.locator(".page .row button").first().click();
  await expect(p).toHaveURL(url);
  await go(p, "知识库");
  await p.getByLabel("检索问题").fill("STM32 定时器的预分频器有什么作用？");
  await button(p, "检索").click();
  await expect(p.locator(".searchArea .part").first()).toContainText("幻灯片1");
  await capture(p, "knowledge");
  await p.getByLabel("当前课程").selectOption("ds");
  await expect(p.locator(".page")).toContainText("暂无材料");
  await p.getByLabel("检索问题").fill("预分频器");
  await button(p, "检索").click();
  await expect(p.locator(".searchArea")).toContainText("命中 0");
  await expect(p.locator(".page")).not.toContainText("定时器课件.pptx");
  expect(errors).toEqual([]);
});
test("本地评测与无密钥提示", async ({ page: p }) => {
  const errors = monitor(p);
  await p.goto("/settings");
  await expect(p.locator(".notice")).toContainText("未配置 API");
  await expect(button(p, "测试已保存的连接")).toBeDisabled();
  await go(p, "评测中心");
  await expect(p.locator(".metrics")).toContainText("15 / 15");
  await button(p, "运行离线评测").click();
  await expect(p.getByLabel("评测版本").locator("option")).toHaveCount(3, {
    timeout: 45000,
  });
  await capture(p, "evaluation");
  await p.locator(".page .row").first().click();
  await expect(p.locator(".timeline")).toContainText("扫描实验材料");
  expect(errors).toEqual([]);
});
test("上传失败、同名另存和去重", async ({ page: p }) => {
  await p.goto("/materials?course=ds&job=09");
  const send = async (name: string, text: string) => {
    await upload(p).setInputFiles({
      name,
      buffer: Buffer.from(text),
      mimeType: "text/plain",
    });
    await button(p, "确认上传 1 份").click();
  };
  await send("output.txt", "one");
  await expect(p.locator(".staged")).toContainText("已上传");
  await send("output.txt", "two");
  await expect(p.locator(".staged")).toContainText("另存为");
  await send("output.txt", "two");
  await expect(p.locator(".staged")).toContainText("跳过重复");
  await expect(p.locator(".file")).toHaveCount(2);
  await send("invalid.exe", "unsupported");
  await expect(p.locator(".error")).toContainText("不支持");
});
test("真实运行时停止和 SSE 收尾", async ({ page: p }) => {
  const errors = monitor(p);
  const events: string[] = [];
  p.on("response", (r) => {
    if (r.url().endsWith("/events")) events.push(r.headers()["content-type"]);
  });
  await p.goto("/");
  await p.getByLabel("实验编号").fill("88");
  await button(p, "发送任务").click();
  await button(p, "停止任务").click();
  await expect(p.locator(".chatHead")).toContainText("已停止");
  expect(events.some((x) => x.includes("text/event-stream"))).toBeTruthy();
  expect(errors).toEqual([]);
});
test("在线授权取消后不启动任务", async ({ page: p }) => {
  const errors = monitor(p);
  await p.goto("/settings");
  await p.getByLabel("Base URL").fill("https://example.invalid/v1");
  await p.getByLabel("对话模型").fill("example");
  await p.getByLabel("API Key").fill("local-example");
  await button(p, "保存配置").click();
  await expect(p.locator(".notice")).toContainText("已配置 API");
  await button(p, "测试已保存的连接").click();
  await expect(p.getByRole("dialog")).toContainText("模型列表");
  await button(p, "取消").click();
  await go(p, "工作台");
  await p.getByLabel("运行模型").selectOption("model");
  await p.getByLabel("实验编号").fill("06");
  await p.getByLabel("实验任务").fill("仅验证授权弹窗");
  await button(p, "发送任务").click();
  await expect(p.getByRole("dialog")).toContainText("example.invalid");
  await expect(p.getByRole("dialog")).toContainText("不发送图片");
  await button(p, "取消").click();
  await expect(p.locator(".chatHead")).toContainText("待开始");
  expect(await p.evaluate(() => JSON.stringify(localStorage))).not.toContain(
    "local-example",
  );
  expect(errors).toEqual([]);
});
