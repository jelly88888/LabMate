import { expect, it } from "vitest";
import { detectJob, jobNumber } from "./api";
it("识别中文任务编号", () => {
  expect(detectJob("完成单片机实验六")).toBe("06");
  expect(detectJob("实验二十一")).toBe("21");
  expect(detectJob("实验12")).toBe("12");
});
it("无编号时保持空值", () => {
  expect(detectJob("检查实验要求")).toBe("");
});
it("补全实验编号", () => {
  expect(jobNumber("6")).toBe("06");
  expect(jobNumber("010")).toBe("10");
});
it("拒绝空值和路径", () => {
  expect(jobNumber("")).toBe("");
  expect(jobNumber("../1")).toBe("");
});
