import { describe, expect, it } from "vitest";
import { isTypingContext, reviewKeyAction } from "./shortcuts";

describe("review keyboard shortcuts", () => {
  it("Space and Enter reveal the answer", () => {
    expect(reviewKeyAction({ revealed: false }, { key: " " })).toEqual({ type: "reveal" });
    expect(reviewKeyAction({ revealed: false }, { key: "Enter" })).toEqual({ type: "reveal" });
  });

  it("1-4 grade Again, Hard, Good, Easy once revealed", () => {
    const grades = ["1", "2", "3", "4"].map((key) => reviewKeyAction({ revealed: true }, { key }));
    expect(grades).toEqual([
      { type: "grade", grade: "again" },
      { type: "grade", grade: "hard" },
      { type: "grade", grade: "good" },
      { type: "grade", grade: "easy" },
    ]);
  });

  it("does not grade before the answer is shown", () => {
    expect(reviewKeyAction({ revealed: false }, { key: "3" })).toBeNull();
  });

  it("does not reveal again or treat Space as a grade once revealed", () => {
    expect(reviewKeyAction({ revealed: true }, { key: " " })).toBeNull();
    expect(reviewKeyAction({ revealed: true }, { key: "5" })).toBeNull();
    expect(reviewKeyAction({ revealed: true }, { key: "a" })).toBeNull();
  });

  it("ignores keys typed into fields", () => {
    for (const tagName of ["INPUT", "textarea", "SELECT"]) {
      expect(reviewKeyAction({ revealed: true }, { key: "3", target: { tagName } })).toBeNull();
    }
    expect(reviewKeyAction({ revealed: true }, { key: "3", target: { tagName: "DIV", isContentEditable: true } })).toBeNull();
  });

  it("ignores modified and repeated keys", () => {
    expect(reviewKeyAction({ revealed: true }, { key: "1", ctrlKey: true })).toBeNull();
    expect(reviewKeyAction({ revealed: true }, { key: "1", metaKey: true })).toBeNull();
    expect(reviewKeyAction({ revealed: true }, { key: "1", altKey: true })).toBeNull();
    expect(reviewKeyAction({ revealed: true }, { key: "1", repeat: true })).toBeNull();
  });

  it("does nothing while a review is being saved", () => {
    expect(reviewKeyAction({ revealed: true, busy: true }, { key: "3" })).toBeNull();
  });

  it("leaves Space and Enter to a focused button, and Enter to a focused link", () => {
    expect(reviewKeyAction({ revealed: false }, { key: "Enter", target: { tagName: "BUTTON" } })).toBeNull();
    expect(reviewKeyAction({ revealed: false }, { key: " ", target: { tagName: "BUTTON" } })).toBeNull();
    expect(reviewKeyAction({ revealed: false }, { key: "Enter", target: { tagName: "A" } })).toBeNull();
    // Space on a link (the nav link you just clicked) still shows the answer.
    expect(reviewKeyAction({ revealed: false }, { key: " ", target: { tagName: "A" } })).toEqual({ type: "reveal" });
    // Digits still work from a focused grade button.
    expect(reviewKeyAction({ revealed: true }, { key: "2", target: { tagName: "BUTTON" } })).toEqual({
      type: "grade",
      grade: "hard",
    });
  });

  it("detects typing contexts", () => {
    expect(isTypingContext({ key: "a", target: { tagName: "input" } })).toBe(true);
    expect(isTypingContext({ key: "a", target: { tagName: "BODY" } })).toBe(false);
    expect(isTypingContext({ key: "a" })).toBe(false);
  });
});
