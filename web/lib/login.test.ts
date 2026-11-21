import { describe, expect, it } from "vitest";
import { callbackError, callbackUrl, isPlausibleEmail, providerLabel, signInErrorMessage } from "./login";

describe("callbackUrl", () => {
  it("returns to /auth/callback with a safe next path", () => {
    expect(callbackUrl("http://localhost:3000", "/courses/c1/notes?x=1")).toBe(
      "http://localhost:3000/auth/callback?next=%2Fcourses%2Fc1%2Fnotes%3Fx%3D1",
    );
    expect(callbackUrl("https://lemma.app", "/")).toBe("https://lemma.app/auth/callback");
  });

  it("drops open-redirect attempts", () => {
    expect(callbackUrl("https://lemma.app", "https://evil.example")).toBe("https://lemma.app/auth/callback");
    expect(callbackUrl("https://lemma.app", "//evil.example")).toBe("https://lemma.app/auth/callback");
  });
});

describe("isPlausibleEmail", () => {
  it("accepts ordinary addresses and rejects the obviously wrong", () => {
    expect(isPlausibleEmail(" ada@example.ac.uk ")).toBe(true);
    for (const bad of ["", "ada", "ada@", "@example.com", "a b@example.com", "ada@example"]) {
      expect(isPlausibleEmail(bad)).toBe(false);
    }
  });
});

describe("providerLabel", () => {
  it("names known providers and capitalises others", () => {
    expect(providerLabel("google")).toBe("Google");
    expect(providerLabel("github")).toBe("GitHub");
    expect(providerLabel("discord")).toBe("Discord");
  });
});

describe("callbackError", () => {
  it("reads Supabase errors from the query or the hash", () => {
    expect(callbackError("?error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid", "")).toMatch(
      /expired/,
    );
    expect(callbackError("", "#error=server_error&error_description=Database+error")).toBe(
      "Sign-in failed: Database error",
    );
    expect(callbackError("?code=abc&next=%2F", "")).toBeNull();
  });
});

describe("signInErrorMessage", () => {
  it("turns network and rate-limit errors into plain advice", () => {
    expect(signInErrorMessage(new TypeError("Failed to fetch"), "x")).toMatch(/Can't reach/);
    expect(signInErrorMessage(new Error("Email rate limit exceeded"), "x")).toMatch(/Too many/);
    expect(signInErrorMessage(new Error("Signups not allowed for otp"), "x")).toBe("Signups not allowed for otp");
    expect(signInErrorMessage("nope", "fallback")).toBe("fallback");
  });
});
