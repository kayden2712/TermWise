import { Fragment, useState, type ReactNode } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import type { VariantEvidenceDTO } from "../api/types";

export interface EvidenceDiffProps {
  evidence: VariantEvidenceDTO[];
  canonicalTerm: string;
  defaultOpen?: boolean;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function highlightMatches(
  text: string,
  needle: string,
  markClassName: string
): ReactNode {
  const trimmed = needle.trim();
  if (!trimmed) {
    return text;
  }

  const regex = new RegExp(`(${escapeRegExp(trimmed)})`, "gi");
  const parts = text.split(regex);
  if (parts.length <= 1) {
    return text;
  }

  return parts.map((part, index) =>
    index % 2 === 1 ? (
      <mark key={index} className={markClassName}>
        {part}
      </mark>
    ) : (
      <Fragment key={index}>{part}</Fragment>
    )
  );
}

const BEFORE_MARK_CLASS =
  "rounded bg-[var(--color-warning-soft)] px-1 font-medium text-[var(--color-warning)] line-through decoration-[var(--color-warning)]";

const AFTER_MARK_CLASS =
  "rounded bg-[var(--color-verified-soft)] px-1 font-medium text-[var(--color-verified)]";

export function EvidenceDiff({
  evidence,
  canonicalTerm,
  defaultOpen = false,
}: EvidenceDiffProps) {
  const [expanded, setExpanded] = useState(false);

  if (evidence.length === 0) {
    return null;
  }

  const visibleItems = defaultOpen
    ? expanded
      ? evidence
      : evidence.slice(0, 1)
    : expanded
      ? evidence
      : [];

  const remainingCount = evidence.length - 1;
  const showToggle = defaultOpen ? evidence.length > 1 : evidence.length > 0;

  return (
    <div className="space-y-2.5">
      {visibleItems.length > 0 && (
        <ul className="space-y-2">
          {visibleItems.map((ev, index) => (
            <li
              key={`${ev.segment_id}-${ev.variant}-${index}`}
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] p-3 text-sm"
            >
              <div className="mb-2 flex items-center justify-between gap-2 text-xs text-[var(--color-ink-muted)]">
                <span className="font-medium text-[var(--color-ink)]">
                  Biến thể: {ev.variant}
                </span>
                <span className="rounded bg-[var(--color-surface-muted)] px-2 py-0.5 font-medium text-[var(--color-ink-muted)] tabular-nums">
                  Khớp {ev.match_count} đoạn
                </span>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-baseline gap-2">
                  <span className="w-12 shrink-0 text-xs font-semibold text-[var(--color-warning)]">
                    Trước
                  </span>
                  <p className="min-w-0 flex-1 leading-relaxed text-[var(--color-ink)] wrap-anywhere">
                    {highlightMatches(
                      ev.sentence,
                      ev.variant,
                      BEFORE_MARK_CLASS
                    )}
                  </p>
                </div>

                <div className="flex items-baseline gap-2">
                  <span className="w-12 shrink-0 text-xs font-semibold text-[var(--color-verified)]">
                    Sau
                  </span>
                  <p className="min-w-0 flex-1 leading-relaxed text-[var(--color-ink)] wrap-anywhere">
                    {highlightMatches(
                      ev.replaced,
                      canonicalTerm,
                      AFTER_MARK_CLASS
                    )}
                  </p>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}

      {showToggle && (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
          className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-semibold text-[var(--color-primary)] transition-colors hover:bg-[var(--color-primary-soft)] tabular-nums"
        >
          {expanded ? (
            <>
              <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{defaultOpen ? "Thu gọn ví dụ" : "Ẩn ví dụ"}</span>
            </>
          ) : (
            <>
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {defaultOpen
                  ? `+${remainingCount} ví dụ khác`
                  : `Xem ${evidence.length} ví dụ`}
              </span>
            </>
          )}
        </button>
      )}
    </div>
  );
}
