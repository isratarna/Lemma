import type { ReferenceAnswer, Verdict } from "@/lib/api";
import { verifierBadge, type VerifierKind } from "@/lib/papers";
import { Badge, type BadgeTone } from "@/components/ui";

const TONE: Record<VerifierKind, BadgeTone> = {
  verified: "success",
  disagrees: "danger",
  unverifiable: "warning",
  unchecked: "neutral",
};

const MARK: Record<VerifierKind, string> = {
  verified: "✅",
  disagrees: "❌",
  unverifiable: "?",
  unchecked: "–",
};

type Checked = Pick<
  ReferenceAnswer,
  "verdict" | "verifier_enabled" | "verifier_reason" | "computed" | "corrected_answer" | "final_answer"
>;

/** The answer checker's verdict as a badge: Verified, Disagrees, Unverifiable or Not checked. */
export function VerifierPill({ answer, showDetail = true }: { answer: Checked; showDetail?: boolean }) {
  const b = verifierBadge(answer);
  return (
    <span className="inline-flex flex-col items-start gap-0.5" data-verdict={answer.verdict ?? "none"}>
      <Badge tone={TONE[b.kind]} title={answer.verdict ? "Checked by re-computing the answer in code" : undefined}>
        <span aria-hidden>{MARK[b.kind]}</span>
        {b.label}
      </Badge>
      {showDetail && b.detail && <span className="max-w-prose text-xs text-fg-muted">{b.detail}</span>}
    </span>
  );
}

/** A verdict alone (quiz items only carry the verdict, not the full check). */
export function VerdictPill({ verdict }: { verdict: Verdict | null }) {
  return (
    <VerifierPill
      showDetail={false}
      answer={{
        verdict,
        verifier_enabled: true,
        verifier_reason: null,
        computed: null,
        corrected_answer: null,
        final_answer: null,
      }}
    />
  );
}
