import { describe, expect, it } from "vitest";
import { symptomLines } from "./symptomLines";

describe("symptomLines", () => {
  it("lists each ticked symptom for the clinician to complete", () => {
    expect(symptomLines("", [], ["Low mood", "Panic"])).toBe("Low mood: \nPanic: ");
  });

  it("adds a newly ticked symptom under what is already written", () => {
    expect(symptomLines("Low mood: most days", ["Low mood"], ["Low mood", "Panic"])).toBe(
      "Low mood: most days\nPanic: ",
    );
  });

  it("removes an unticked symptom's line only while it is still empty", () => {
    const text = "Low mood: most days\nPanic: ";
    expect(symptomLines(text, ["Low mood", "Panic"], ["Low mood"])).toBe("Low mood: most days");
    expect(symptomLines(text, ["Low mood", "Panic"], ["Panic"])).toBe(text);
  });

  it("keeps free text and does not repeat a symptom already described", () => {
    const prose = "Two months of low mood.\nLow mood: worse in the morning";
    expect(symptomLines(prose, [], ["Low mood"])).toBe(prose);
  });
});
