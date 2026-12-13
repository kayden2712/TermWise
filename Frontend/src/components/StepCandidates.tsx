import { useEffect, useMemo, useState, type RefObject } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  Circle,
  FileText,
  Info,
  Languages,
  Loader2,
  Mic,
  RotateCcw,
  Search,
  ShieldAlert,
  Tag,
  X,
} from "lucide-react";
import type {
  EditableCandidate,
  SourceFilter,
  TermSource,
  WizardState,
} from "../api/types";
import type { ApiClientError } from "../api/client";
import type { WizardAction } from "../hooks/useWizardState";
import { EvidenceDiff } from "./EvidenceDiff";
import { ErrorAlert } from "./ErrorAlert";

export interface StepCandidatesProps {
  state: WizardState;
  dispatch: React.Dispatch<WizardAction>;
  onBack: () => void;
  onStartConvert: () => void | Promise<void>;
  isSubmitting?: boolean;
  submitError?: ApiClientError | null;
  headingRef?: RefObject<HTMLHeadingElement | null>;
}

type ConcreteSource = "wiki" | "asr_raw" | "doc";

const CONCRETE_SOURCES: readonly ConcreteSource[] = ["wiki", "asr_raw", "doc"];

const SOURCE_LABELS: Record<ConcreteSource, string> = {
  wiki: "Wikipedia",
  asr_raw: "Bản ghi thô",
  doc: "Tài liệu",
};

function getSourceMeta(source: TermSource): {
  label: string;
  badgeClass: string;
  icon: "wiki" | "asr_raw" | "doc" | "other";
} {
  if (source === "wiki") {
    return {
      label: "Wikipedia",
      badgeClass:
        "border-secondary-blue-border bg-secondary-blue-soft text-secondary-blue",
      icon: "wiki",
    };
  }
  if (source === "asr_raw") {
    return {
      label: "Bản ghi thô",
      badgeClass: "border-amber-border bg-amber-tint text-on-amber-tint",
      icon: "asr_raw",
    };
  }
  if (source === "doc") {
    return {
      label: "Tài liệu",
      badgeClass:
        "border-card-border bg-surface-elevated text-on-surface-variant",
      icon: "doc",
    };
  }
  return {
    label: source,
    badgeClass:
      "border-card-border bg-surface-elevated text-on-surface-variant",
    icon: "other",
  };
}

function SourceIcon({ kind }: { kind: "wiki" | "asr_raw" | "doc" | "other" }) {
  switch (kind) {
    case "wiki":
      return <BookOpen className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
    case "asr_raw":
      return <Mic className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
    case "doc":
      return <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
    default:
      return <Tag className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
  }
}

function matchesSearch(
  item: EditableCandidate,
  normalizedQuery: string
): boolean {
  if (!normalizedQuery) {
    return true;
  }
  const termLower = item.candidate.term.term.toLocaleLowerCase("vi");
  if (termLower.includes(normalizedQuery)) {
    return true;
  }
  const viLower = item.candidate.term.vi_equivalent?.toLocaleLowerCase("vi");
  if (viLower && viLower.includes(normalizedQuery)) {
    return true;
  }
  return item.variants.some((variant) =>
    variant.toLocaleLowerCase("vi").includes(normalizedQuery)
  );
}

export function StepCandidates({
  state,
  dispatch,
  onBack,
  onStartConvert,
  isSubmitting = false,
  submitError = null,
  headingRef,
}: StepCandidatesProps) {
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>("all");
  const [searchQuery, setSearchQuery] = useState("");

  useEffect(() => {
    const root = document.documentElement;
    const prevScrollPaddingBottom = root.style.scrollPaddingBottom;
    root.style.scrollPaddingBottom = "11rem";
    return () => {
      root.style.scrollPaddingBottom = prevScrollPaddingBottom;
    };
  }, []);

  const totalCount = state.candidates.length;
  const selectedCount = useMemo(
    () => state.candidates.filter((item) => item.selected).length,
    [state.candidates]
  );

  const sourceCounts = useMemo(() => {
    const counts: Record<SourceFilter, number> = {
      all: state.candidates.length,
      wiki: 0,
      asr_raw: 0,
      doc: 0,
    };
    for (const item of state.candidates) {
      const src = item.candidate.term.source;
      if (src === "wiki" || src === "asr_raw" || src === "doc") {
        counts[src] += 1;
      }
    }
    return counts;
  }, [state.candidates]);

  const selectedCountForActiveSource = useMemo(() => {
    if (sourceFilter === "all") {
      return selectedCount;
    }
    return state.candidates.filter(
      (item) => item.candidate.term.source === sourceFilter && item.selected
    ).length;
  }, [state.candidates, sourceFilter, selectedCount]);

  const filteredCandidates = useMemo(() => {
    const normalizedQuery = searchQuery.trim().toLocaleLowerCase("vi");
    return state.candidates.filter((item) => {
      if (
        sourceFilter !== "all" &&
        item.candidate.term.source !== sourceFilter
      ) {
        return false;
      }
      return matchesSearch(item, normalizedQuery);
    });
  }, [state.candidates, sourceFilter, searchQuery]);

  const isNoGlossaryFallback =
    selectedCount === 0 && state.topicMode === "new_topic";
  const needsGlossaryName =
    state.saveGlossaryEnabled &&
    selectedCount > 0 &&
    state.glossaryDomainName.trim() === "";
  const isPrimaryDisabled = isSubmitting || needsGlossaryName;

  const filterTabs: { key: SourceFilter; label: string; count: number }[] = [
    { key: "all", label: "Tất cả", count: sourceCounts.all },
    { key: "wiki", label: "Wikipedia", count: sourceCounts.wiki },
    { key: "asr_raw", label: "Bản ghi thô", count: sourceCounts.asr_raw },
    { key: "doc", label: "Tài liệu", count: sourceCounts.doc },
  ];

  function handleDeselectAll() {
    for (const src of CONCRETE_SOURCES) {
      dispatch({ type: "SELECT_BY_SOURCE", source: src, selected: false });
    }
    for (const item of state.candidates) {
      const src = item.candidate.term.source;
      if (
        item.selected &&
        src !== "wiki" &&
        src !== "asr_raw" &&
        src !== "doc"
      ) {
        dispatch({ type: "TOGGLE_CANDIDATE", id: item.id });
      }
    }
  }

  return (
    <div className="w-full space-y-6 pb-8 scroll-pb-32 font-sans text-on-surface">
      {/* Header */}
      <header className="space-y-2">
        <h1
          ref={headingRef}
          tabIndex={-1}
          className="text-2xl font-bold tracking-tight text-on-surface outline-none sm:text-3xl"
        >
          Duyệt danh sách thuật ngữ
        </h1>
        <p className="text-sm leading-relaxed text-on-surface-variant sm:text-base">
          Không có thuật ngữ nào tự động đi vào bộ từ điển nếu bạn chưa đánh dấu
          chọn. Hãy xem ví dụ thay thế và gỡ các biến thể sai trước khi bắt đầu
          chuyển đổi.
        </p>
      </header>

      {/* Preparation warnings */}
      {state.candidateWarnings.length > 0 && (
        <div
          role="region"
          aria-label="Cảnh báo từ bước chuẩn bị"
          className="rounded-xl border border-amber-border bg-amber-tint p-4"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle
              className="mt-0.5 h-5 w-5 shrink-0 text-on-amber-tint"
              aria-hidden="true"
            />
            <div className="min-w-0 flex-1 space-y-1.5">
              <p className="text-sm font-semibold text-on-amber-tint">
                Lưu ý khi chuẩn bị thuật ngữ
              </p>
              <ul className="list-disc space-y-1 pl-4 text-sm text-on-surface">
                {state.candidateWarnings.map((warning, idx) => (
                  <li key={idx} className="wrap-anywhere">
                    {warning}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}

      {/* Submit error */}
      {submitError && (
        <ErrorAlert
          message_vi={submitError.message_vi}
          hint_vi={submitError.hint_vi}
          autoFocus
          onRetry={onStartConvert}
        />
      )}

      {/* Filter & Safe Bulk-Selection Toolbar */}
      <section
        aria-label="Bộ lọc và chọn nhanh thuật ngữ"
        className="space-y-3 rounded-xl border border-card-border bg-card-surface p-4"
      >
        {/* Source filter pills */}
        <div
          role="group"
          aria-label="Lọc theo nguồn thuật ngữ"
          className="flex flex-wrap gap-2"
        >
          {filterTabs.map((tab) => {
            const active = sourceFilter === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                aria-pressed={active}
                onClick={() => setSourceFilter(tab.key)}
                className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border px-3.5 py-2 text-sm font-medium transition-colors tabular-nums ${
                  active
                    ? "border-primary bg-primary text-on-primary"
                    : "border-card-border bg-surface text-on-surface hover:bg-surface-elevated"
                }`}
              >
                <span>{tab.label}</span>
                <span
                  className={
                    active ? "text-on-primary/80" : "text-on-surface-variant"
                  }
                >
                  ({tab.count})
                </span>
              </button>
            );
          })}
        </div>

        {/* Search + Safe bulk actions */}
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          {/* Search input */}
          <div className="relative min-w-0 flex-1 md:max-w-md">
            <Search
              className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-on-surface-variant"
              aria-hidden="true"
            />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Tìm thuật ngữ hoặc biến thể"
              placeholder="Tìm thuật ngữ, biến thể hoặc nghĩa tiếng Việt..."
              className="min-h-[44px] w-full rounded-lg border border-card-border bg-surface py-2 pr-10 pl-10 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
            />
            {searchQuery.length > 0 && (
              <button
                type="button"
                onClick={() => setSearchQuery("")}
                aria-label="Xóa tìm kiếm"
                className="absolute top-1/2 right-1.5 inline-flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-elevated hover:text-on-surface"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </div>

          {/* Safe bulk selection buttons */}
          <div className="flex flex-wrap items-center gap-2">
            {sourceFilter === "all" ? (
              <>
                <button
                  type="button"
                  disabled={sourceCounts.wiki === 0 || isSubmitting}
                  onClick={() =>
                    dispatch({
                      type: "SELECT_BY_SOURCE",
                      source: "wiki",
                      selected: true,
                    })
                  }
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-secondary-blue-border bg-secondary-blue-soft px-3.5 py-2 text-sm font-semibold text-secondary-blue transition-colors hover:bg-secondary-blue-soft/80 disabled:cursor-not-allowed disabled:opacity-50 tabular-nums"
                >
                  <BookOpen className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>Chọn tất cả Wikipedia ({sourceCounts.wiki})</span>
                </button>
                <button
                  type="button"
                  disabled={selectedCount === 0 || isSubmitting}
                  onClick={handleDeselectAll}
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-card-border bg-surface px-3.5 py-2 text-sm font-medium text-on-surface transition-colors hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <span>Bỏ chọn tất cả</span>
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  disabled={sourceCounts[sourceFilter] === 0 || isSubmitting}
                  onClick={() =>
                    dispatch({
                      type: "SELECT_BY_SOURCE",
                      source: sourceFilter,
                      selected: true,
                    })
                  }
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-amber-border bg-amber-tint px-3.5 py-2 text-sm font-semibold text-on-amber-tint transition-colors hover:bg-amber-tint/80 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <span>Chọn tất cả {SOURCE_LABELS[sourceFilter]}</span>
                </button>
                <button
                  type="button"
                  disabled={
                    selectedCountForActiveSource === 0 || isSubmitting
                  }
                  onClick={() =>
                    dispatch({
                      type: "SELECT_BY_SOURCE",
                      source: sourceFilter,
                      selected: false,
                    })
                  }
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-card-border bg-surface px-3.5 py-2 text-sm font-medium text-on-surface transition-colors hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <span>Bỏ chọn {SOURCE_LABELS[sourceFilter]}</span>
                </button>
              </>
            )}
          </div>
        </div>
      </section>

      {/* Candidate List */}
      {totalCount === 0 ? (
        <div className="rounded-xl border border-card-border bg-card-surface p-8 text-center">
          <p className="text-lg font-semibold text-on-surface">
            Không tìm thấy thuật ngữ ứng viên nào
          </p>
          <p className="mt-1.5 text-sm text-on-surface-variant">
            Bạn có thể quay lại bước Chủ đề để điều chỉnh nguồn tìm kiếm hoặc
            tiếp tục chuyển đổi mà không dùng gói thuật ngữ.
          </p>
        </div>
      ) : filteredCandidates.length === 0 ? (
        <div className="rounded-xl border border-card-border bg-card-surface p-8 text-center">
          <p className="text-lg font-semibold text-on-surface">
            Không có thuật ngữ khớp bộ lọc
          </p>
          <p className="mt-1.5 text-sm text-on-surface-variant">
            Thử đổi nguồn lọc hoặc xóa từ khóa tìm kiếm để xem lại toàn bộ danh
            sách.
          </p>
          <button
            type="button"
            onClick={() => {
              setSourceFilter("all");
              setSearchQuery("");
            }}
            className="mt-4 inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-card-border bg-surface px-4 py-2 text-sm font-semibold text-on-surface transition-colors hover:bg-surface-elevated"
          >
            <RotateCcw className="h-4 w-4" aria-hidden="true" />
            <span>Xóa bộ lọc</span>
          </button>
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border border-card-border bg-card-surface">
          {/* Desktop table column header */}
          <div
            aria-hidden="true"
            className="hidden border-b border-card-border bg-surface px-4 py-3 text-xs font-semibold tracking-wide text-on-surface-variant uppercase md:grid md:grid-cols-[44px_minmax(0,1.25fr)_minmax(0,0.85fr)_minmax(0,1.5fr)_minmax(0,0.95fr)] md:items-center md:gap-4"
          >
            <span className="sr-only">Chọn</span>
            <span>Thuật ngữ</span>
            <span>Nguồn</span>
            <span>Biến thể</span>
            <span>Trạng thái &amp; Cờ</span>
          </div>

          <ul
            aria-label="Danh sách thuật ngữ ứng viên"
            className="divide-y divide-card-border"
          >
            {filteredCandidates.map((item) => {
              const sourceMeta = getSourceMeta(item.candidate.term.source);
              const isUnverified =
                item.candidate.term.source === "asr_raw" ||
                item.candidate.status === "unverified";

              return (
                <li
                  key={item.id}
                  className={`scroll-mb-40 p-4 transition-colors ${
                    item.selected
                      ? "bg-amber-tint/40 hover:bg-amber-tint/55"
                      : "bg-card-surface hover:bg-surface-elevated"
                  }`}
                >
                  <div className="flex flex-col gap-3 md:grid md:grid-cols-[44px_minmax(0,1.25fr)_minmax(0,0.85fr)_minmax(0,1.5fr)_minmax(0,0.95fr)] md:items-start md:gap-4">
                    {/* Mobile top header row / Desktop cols 1 & 2 */}
                    <div className="flex items-start gap-2 md:contents">
                      {/* Col 1: Checkbox */}
                      <div className="shrink-0">
                        <label className="inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-lg hover:bg-surface-elevated">
                          <input
                            type="checkbox"
                            checked={item.selected}
                            disabled={isSubmitting}
                            onChange={() =>
                              dispatch({ type: "TOGGLE_CANDIDATE", id: item.id })
                            }
                            aria-label={`Chọn thuật ngữ ${item.candidate.term.term}`}
                            className="scroll-mb-40 h-5 w-5 cursor-pointer rounded border-card-border bg-surface accent-primary disabled:cursor-not-allowed"
                          />
                        </label>
                      </div>

                      {/* Col 2: Term + vi_equivalent + Keep English toggle */}
                      <div className="min-w-0 flex-1 space-y-2 pt-1.5 md:pt-1">
                        <div>
                          <p className="text-base font-semibold text-on-surface wrap-anywhere">
                            {item.candidate.term.term}
                          </p>
                          {item.candidate.term.vi_equivalent && (
                            <p className="mt-0.5 text-xs text-on-surface-variant wrap-anywhere">
                              {item.candidate.term.vi_equivalent}
                            </p>
                          )}
                        </div>
                        <button
                          type="button"
                          aria-pressed={item.keepEnglish}
                          disabled={isSubmitting}
                          onClick={() =>
                            dispatch({
                              type: "TOGGLE_CANDIDATE_KEEP_ENGLISH",
                              id: item.id,
                            })
                          }
                          className={`scroll-mb-40 inline-flex min-h-[34px] items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                            item.keepEnglish
                              ? "border-amber-border bg-amber-tint text-on-amber-tint"
                              : "border-card-border bg-surface-elevated text-on-surface-variant hover:text-on-surface"
                          }`}
                        >
                          {item.keepEnglish ? (
                            <Check
                              className="h-3.5 w-3.5 shrink-0"
                              aria-hidden="true"
                            />
                          ) : (
                            <Languages
                              className="h-3.5 w-3.5 shrink-0"
                              aria-hidden="true"
                            />
                          )}
                          <span>Giữ tiếng Anh</span>
                        </button>
                      </div>
                    </div>

                    {/* Col 3: Source badge + source_title */}
                    <div className="min-w-0 space-y-1 pl-11 md:pt-1.5 md:pl-0">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${sourceMeta.badgeClass}`}
                      >
                        <SourceIcon kind={sourceMeta.icon} />
                        <span>{sourceMeta.label}</span>
                      </span>
                      {item.candidate.term.source_title && (
                        <p className="text-xs text-on-surface-variant wrap-anywhere">
                          {item.candidate.term.source_title}
                        </p>
                      )}
                    </div>

                    {/* Col 4: Variants chips + inline Undo */}
                    <div className="min-w-0 space-y-1.5 pl-11 md:pt-1 md:pl-0">
                      <span className="block text-xs font-medium text-on-surface-variant md:hidden">
                        Biến thể
                      </span>
                      <div className="flex flex-wrap items-center gap-2">
                        {item.variants.map((variant) => (
                          <span
                            key={variant}
                            className="inline-flex max-w-full min-w-0 items-center gap-1 rounded-full border border-card-border bg-surface-elevated py-0.5 pr-1 pl-2.5 text-xs font-medium text-on-surface"
                          >
                            <span className="min-w-0 truncate whitespace-nowrap">
                              {variant}
                            </span>
                            <button
                              type="button"
                              disabled={isSubmitting}
                              onClick={() =>
                                dispatch({
                                  type: "REMOVE_VARIANT",
                                  id: item.id,
                                  variant,
                                })
                              }
                              aria-label={`Gỡ biến thể ${variant}`}
                              className="scroll-mb-40 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-error-container hover:text-error disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              <X className="h-3.5 w-3.5" aria-hidden="true" />
                            </button>
                          </span>
                        ))}

                        {item.variants.length === 0 &&
                          item.removedVariants.length === 0 && (
                            <span className="text-xs italic text-on-surface-variant">
                              Không có biến thể
                            </span>
                          )}

                        {item.removedVariants.length > 0 && (
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() =>
                              dispatch({
                                type: "UNDO_REMOVED_VARIANTS",
                                id: item.id,
                              })
                            }
                            className="scroll-mb-40 inline-flex min-h-[32px] items-center gap-1 rounded-full border border-amber-border bg-amber-tint px-2.5 py-1 text-xs font-semibold text-on-amber-tint transition-colors hover:bg-amber-tint/80 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <RotateCcw
                              className="h-3 w-3 shrink-0"
                              aria-hidden="true"
                            />
                            <span>Hoàn tác</span>
                          </button>
                        )}
                      </div>
                    </div>

                    {/* Col 5: Status & Flags */}
                    <div className="min-w-0 space-y-1.5 pl-11 md:pt-1.5 md:pl-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        {item.selected ? (
                          <span className="inline-flex items-center gap-1 rounded-full border border-secondary-blue-border bg-secondary-blue-soft px-2.5 py-0.5 text-xs font-semibold text-secondary-blue">
                            <CheckCircle2
                              className="h-3.5 w-3.5 shrink-0"
                              aria-hidden="true"
                            />
                            <span>Đã chọn</span>
                          </span>
                        ) : isUnverified ? (
                          <span className="inline-flex items-center gap-1 rounded-full border border-amber-border bg-amber-tint px-2.5 py-0.5 text-xs font-semibold text-on-amber-tint">
                            <ShieldAlert
                              className="h-3.5 w-3.5 shrink-0"
                              aria-hidden="true"
                            />
                            <span>Chưa xác thực</span>
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 rounded-full border border-card-border bg-surface-elevated px-2.5 py-0.5 text-xs font-medium text-on-surface-variant">
                            <Circle
                              className="h-3.5 w-3.5 shrink-0"
                              aria-hidden="true"
                            />
                            <span>Chưa chọn</span>
                          </span>
                        )}

                        {item.candidate.flags.map((flag) => (
                          <span
                            key={flag}
                            className="inline-flex items-center gap-1 rounded-full border border-amber-border bg-amber-tint px-2.5 py-0.5 text-xs font-medium text-on-amber-tint"
                          >
                            <AlertTriangle
                              className="h-3.5 w-3.5 shrink-0"
                              aria-hidden="true"
                            />
                            <span className="wrap-anywhere">{flag}</span>
                          </span>
                        ))}
                      </div>
                    </div>
                  </div>

                  {/* EvidenceDiff directly beneath row */}
                  {item.candidate.evidence.length > 0 && (
                    <div className="mt-3 pl-0 md:pl-[60px]">
                      <EvidenceDiff
                        evidence={item.candidate.evidence}
                        canonicalTerm={item.candidate.term.term}
                        defaultOpen={isUnverified}
                      />
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {/* 0-Selected Notice for new_topic */}
      {isNoGlossaryFallback && (
        <div className="flex items-start gap-3 rounded-xl border border-card-border bg-surface-elevated p-4 text-sm text-on-surface">
          <Info
            className="mt-0.5 h-5 w-5 shrink-0 text-primary"
            aria-hidden="true"
          />
          <p className="leading-relaxed">
            Bạn chưa chọn thuật ngữ nào — hệ thống sẽ chạy chuyển đổi không dùng
            gói thuật ngữ.
          </p>
        </div>
      )}

      {/* Sticky Bottom Action Bar */}
      <div className="sticky bottom-0 z-20 rounded-xl border border-card-border bg-card-surface/95 p-4 shadow-[0_-8px_24px_-12px_rgba(0,0,0,0.65)] backdrop-blur-sm">
        <div className="flex flex-col gap-4">
          {/* Status + Save Glossary */}
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <span
              role="status"
              aria-atomic="true"
              className="text-sm font-semibold text-on-surface tabular-nums"
            >
              Đã chọn {selectedCount} trên {totalCount} thuật ngữ
            </span>

            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:gap-3">
              <label
                className={`inline-flex min-h-[44px] items-center gap-2 text-sm font-medium ${
                  selectedCount === 0 || isSubmitting
                    ? "cursor-not-allowed text-on-surface-variant opacity-60"
                    : "cursor-pointer text-on-surface"
                }`}
              >
                <input
                  type="checkbox"
                  checked={state.saveGlossaryEnabled && selectedCount > 0}
                  disabled={selectedCount === 0 || isSubmitting}
                  onChange={(e) =>
                    dispatch({
                      type: "SET_SAVE_GLOSSARY_ENABLED",
                      value: e.target.checked,
                    })
                  }
                  className="h-4 w-4 rounded border-card-border bg-surface accent-primary disabled:cursor-not-allowed"
                />
                <span>Lưu thành gói để dùng lại</span>
              </label>

              {state.saveGlossaryEnabled && selectedCount > 0 && (
                <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-2">
                  <label
                    htmlFor="glossary-name-input"
                    className="text-xs font-medium text-on-surface-variant"
                  >
                    Tên gói
                  </label>
                  <input
                    id="glossary-name-input"
                    type="text"
                    value={state.glossaryDomainName}
                    disabled={isSubmitting}
                    onChange={(e) =>
                      dispatch({
                        type: "SET_GLOSSARY_DOMAIN_NAME",
                        value: e.target.value,
                      })
                    }
                    placeholder="Tên gói (vd: kinh_te)"
                    className="min-h-[44px] w-full rounded-lg border border-card-border bg-surface px-3 py-2 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary sm:w-56"
                  />
                  {needsGlossaryName && (
                    <span className="text-xs font-medium text-on-amber-tint">
                      Nhập tên gói để lưu
                    </span>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Action Buttons */}
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-between">
            <button
              type="button"
              disabled={isSubmitting}
              onClick={onBack}
              className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg border border-card-border bg-surface px-4 py-2.5 text-sm font-semibold text-on-surface transition-colors hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ArrowLeft className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>Quay lại Chủ đề</span>
            </button>

            <button
              type="button"
              disabled={isPrimaryDisabled}
              aria-busy={isSubmitting}
              onClick={onStartConvert}
              className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg bg-primary px-5 py-2.5 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isSubmitting ? (
                <>
                  <Loader2
                    className="h-4 w-4 shrink-0 animate-spin"
                    aria-hidden="true"
                  />
                  <span>Đang bắt đầu chuyển đổi...</span>
                </>
              ) : (
                <>
                  <span>
                    {isNoGlossaryFallback
                      ? "Tiếp tục chuyển đổi (không dùng gói)"
                      : "Bắt đầu chuyển đổi"}
                  </span>
                  <ArrowRight className="h-4 w-4 shrink-0" aria-hidden="true" />
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
