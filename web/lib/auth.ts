/**
 * Auth seam.
 *
 * The backend currently authenticates every request as a stubbed dev user, so
 * there is nothing to send yet. When Supabase Auth is added, this is the one
 * place to change: fetch the current session and return
 * `{ Authorization: `Bearer ${session.access_token}` }`.
 *
 * Every API call (including the PDF fetch done by pdf.js) goes through
 * `getAuthHeaders`, so no other module needs to know how auth works.
 */
export type AuthHeaders = Record<string, string>;

export async function getAuthHeaders(): Promise<AuthHeaders> {
  return {};
}
