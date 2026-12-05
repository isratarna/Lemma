/** Grouping and wording for the slide errata page. */
import type { SlideIssue } from "./api-types";

export interface IssueGroup {
  documentId: string;
  filename: string;
  issues: SlideIssue[];
}

/** Open issues grouped by deck (in first-seen order), each deck's issues by slide number. */
export function groupIssues(
  items: readonly SlideIssue[],
  { includeDismissed = false }: { includeDismissed?: boolean } = {},
): IssueGroup[] {
  const groups = new Map<string, IssueGroup>();
  for (const issue of items) {
    const isDismissed = issue.dismissed || issue.status === "dismissed";
    if (!includeDismissed && isDismissed) continue;
    const g = groups.get(issue.document_id) ?? {
      documentId: issue.document_id,
      filename: issue.filename,
      issues: [],
    };
    g.issues.push(issue);
    groups.set(issue.document_id, g);
  }
  for (const g of groups.values()) {
    g.issues.sort((a, b) => a.slide_number - b.slide_number || a.created_at.localeCompare(b.created_at));
  }
  return [...groups.values()];
}

export function issueConfidenceLabel(c: number): string {
  if (c >= 0.85) return "High confidence";
  if (c >= 0.6) return "Medium confidence";
  return "Low confidence";
}

/** Put text on the clipboard; falls back to a hidden textarea where the async API is blocked. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const el = document.createElement("textarea");
      el.value = text;
      el.setAttribute("readonly", "");
      el.style.position = "fixed";
      el.style.opacity = "0";
      document.body.appendChild(el);
      el.select();
      const ok = document.execCommand("copy");
      el.remove();
      return ok;
    } catch {
      return false;
    }
  }
}
