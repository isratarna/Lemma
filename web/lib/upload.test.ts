import { describe, expect, it } from "vitest";
import { MAX_UPLOAD_BYTES, acceptedUpload, uploadRejection } from "./upload";

const file = (name: string, type = "", size = 1000) => ({ name, type, size });

describe("acceptedUpload", () => {
  it("accepts PDFs and .pptx by type or extension", () => {
    expect(acceptedUpload(file("a.pdf"))).toBe("pdf");
    expect(acceptedUpload(file("blob", "application/pdf"))).toBe("pdf");
    expect(acceptedUpload(file("Deck.PPTX"))).toBe("pptx");
    expect(
      acceptedUpload(file("x", "application/vnd.openxmlformats-officedocument.presentationml.presentation")),
    ).toBe("pptx");
    expect(acceptedUpload(file("notes.docx"))).toBeNull();
  });
});

describe("uploadRejection", () => {
  it("explains old PowerPoint formats, other types, size and empty files", () => {
    expect(uploadRejection(file("old.ppt"))).toMatch(/\.pptx/);
    expect(uploadRejection(file("macro.pptm"))).toMatch(/\.pptx/);
    expect(uploadRejection(file("pic.png", "image/png"))).toMatch(/Only PDF/);
    expect(uploadRejection(file("big.pdf", "application/pdf", MAX_UPLOAD_BYTES + 1))).toMatch(/50 MB/);
    expect(uploadRejection(file("empty.pdf", "application/pdf", 0))).toMatch(/empty/);
    expect(uploadRejection(file("ok.pptx"))).toBeNull();
  });
});
