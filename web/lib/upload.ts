/** Client-side checks before an upload (the server checks again). */

/** Mirrors the server's upload limit (it answers 413 above this). */
export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024;

const PPTX_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation";

/** The `accept` attribute for the file picker. */
export const UPLOAD_ACCEPT = `application/pdf,.pdf,${PPTX_TYPE},.pptx`;

/** PDFs and PowerPoint .pptx files (converted to PDF on the server). */
export function acceptedUpload(file: Pick<File, "name" | "type">): "pdf" | "pptx" | null {
  if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) return "pdf";
  if (file.type === PPTX_TYPE || /\.pptx$/i.test(file.name)) return "pptx";
  return null;
}

/** Why a file is refused before upload, or null if it may be sent. */
export function uploadRejection(file: Pick<File, "name" | "type" | "size">): string | null {
  if (!acceptedUpload(file)) {
    return /\.(ppt|pptm)$/i.test(file.name)
      ? "Old .ppt and .pptm files aren't supported: save the deck as .pptx or export a PDF."
      : "Only PDF and PowerPoint (.pptx) files can be uploaded.";
  }
  if (file.size > MAX_UPLOAD_BYTES) return "That file is larger than 50 MB.";
  if (file.size === 0) return "That file is empty.";
  return null;
}
