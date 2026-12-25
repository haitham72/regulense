import { OPENAI_PROVIDER_MODEL_LABELS } from "../lib/modelLabels";

/** Shown when a lighter or backup model wrote a comparison instead of the primary one. */
export default function AnsweredBy({ model }: { model: string }) {
  return (
    <p className="mt-2 text-[11px] font-semibold" style={{ color: "var(--ink-dim)" }}>
      Answered by {OPENAI_PROVIDER_MODEL_LABELS[model] ?? model} instead of the usual model
    </p>
  );
}
