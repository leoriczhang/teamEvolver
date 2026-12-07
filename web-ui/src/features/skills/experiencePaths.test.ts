import { expect, it } from "vitest";
import { readableExperienceLinks } from "./experiencePaths";

it("shows older Chinese filenames without decoding URL delimiters or unrelated URLs", () => {
  const text = "[原文](references/experience/%E4%B8%89%E7%BB%B4%20%28%E6%A0%B8%E9%AA%8C%29.md)\n"
    + "[外链](https://example.com/references/experience/%E4%B8%89.md)";
  expect(readableExperienceLinks(text)).toBe("[原文](references/experience/三维%20%28核验%29.md)\n"
    + "[外链](https://example.com/references/experience/%E4%B8%89.md)");
});
