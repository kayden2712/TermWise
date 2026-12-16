import { useState } from "react";
import type { ReactNode } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import type { VariantEvidenceDTO } from "../api/types";

export interface EvidenceDiffProps {
  evidence: VariantEvidenceDTO[];
  canonicalTerm: string;
  defaultOpenFirst?: boolean;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function highlightSubstring(
  text: string,
  needle: string,
  highlightClassName: string
): ReactNode {
  const trimmed = needle.trim();
  if (!trimmed) {
    return text;
  }

  const pattern = new RegExp(`(${escapeRegExp(trimmed)})`, "gi");
  const parts = text.split(pattern);
  if (parts.length <= 1) {
    return text;
  }

  return parts.map((part, index) =>
    index % 2 === 1 ? (
      <span key={index} className={highlightClassName}>
        {part}
      </span>
    ) : (
      part
    )
  );
}

const BEFORE_HIGHLIGHT_CLASS =
  "bg-amber-100/80 text-amber-950 line-through decoration-amber-700/60 px-1 rounded";
const AFTER_HIGHLIGHT_CLASS =
  "bg-teal-100 text-teal-900 font-medium px-1 rounded";

export function EvidenceDiff({
  evidence,
  canonicalTerm,
  defaultOpenFirst = true,
}: EvidenceDiffProps) {
  const [expanded, setExpanded] = useState(false);

  if (evidence.length === 0) {
    return null;
  }

  const visibleItems = expanded
    ? evidence
    : defaultOpenFirst
      ? evidence.slice(0, 1)
      : [];
  const hiddenCount = evidence.length - visibleItems.length;
  const hasToggle = defaultOpenFirst ? evidence.length > 1 : evidence.length > 0;

  return (
    <div className="space-y-2.5 rounded-lg border border-border bg-surface-muted/70 p-3 text-sm">
      {visibleItems.map((ev, index) => (
        <div
          key={`${ev.segment_id}-${ev.variant}-${index}`}
          className="space-y-1.5 rounded-md border border-border/80 bg-surface p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-muted">
            <span className="font-medium text-ink-muted">
              Ví dụ #{index + 1}
            </span>
            <span className="rounded-full bg-surface-muted px-2 py-0.5 font-medium text-ink-muted tabular-nums">
              {`Khớp ${ev.match_count} đoạn`}
            </span>
          </div>

          <div className="grid grid-cols-[auto_1fr] items-baseline gap-x-2.5 gap-y-1.5">
            <span className="inline-block rounded bg-warning-soft px-1.5 py-0.5 text-xs font-semibold text-warning">
              Trước
            </span>
            <p className="text-ink wrap-anywhere">
              {highlightSubstring(
                ev.sentence,
                ev.variant,
                BEFORE_HIGHLIGHT_CLASS
              )}
            </p>

            <span className="inline-block rounded bg-verified-soft px-1.5 py-0.5 text-xs font-semibold text-verified">
              Sau
            </span>
            <p className="text-ink wrap-anywhere">
              {highlightSubstring(
                ev.replaced,
                canonicalTerm,
                AFTER_HIGHLIGHT_CLASS
              )}
            </p>
          </div>
        </div>
      ))}

      {hasToggle && (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
          className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm font-medium text-primary transition-colors hover:bg-primary-soft hover:text-primary-hover"
        >
          {expanded ? (
            <>
              <ChevronUp
                className="h-4 w-4 shrink-0"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span>Thu gọn ví dụ</span>
            </>
          ) : (
            <>
              <ChevronDown
                className="h-4 w-4 shrink-0"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span className="tabular-nums">
                {defaultOpenFirst
                  ? `+${hiddenCount} ví dụ khác`
                  : `Xem ${evidence.length} ví dụ`}
              </span>
            </>
          )}
        </button>
      )}
    </div>
  );
}
