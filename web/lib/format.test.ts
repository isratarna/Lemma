import { describe, expect, it } from "vitest";
import { formatCount, formatSeconds, formatUsd, jobKindLabel, purposeLabel } from "./format";

describe("formatters", () => {
  it("formats money without hiding tiny costs", () => {
    expect(formatUsd(0)).toBe("$0.00");
    expect(formatUsd(0.00042)).toBe("$0.0004");
    expect(formatUsd(1.234)).toBe("$1.23");
  });

  it("formats counts and durations", () => {
    expect(formatCount(950)).toBe("950");
    expect(formatCount(12_345)).toBe("12.3k");
    expect(formatCount(2_000_000)).toBe("2M");
    expect(formatSeconds(0)).toBe("0 s");
    expect(formatSeconds(3.21)).toBe("3.2 s");
    expect(formatSeconds(45.6)).toBe("46 s");
    expect(formatSeconds(185)).toBe("3 min 5 s");
  });

  it("labels purposes and job kinds, humanising unknown ones", () => {
    expect(purposeLabel("embed_query")).toBe("Search queries");
    expect(purposeLabel("quiz_items")).toBe("Quiz items");
    expect(jobKindLabel("rebuild_topics")).toBe("Topics");
    expect(jobKindLabel("map_questions")).toBe("Map questions");
  });
});
