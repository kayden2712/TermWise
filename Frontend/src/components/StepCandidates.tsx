import { useId, useMemo, useState } from "react";
import type { JSX } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  BookmarkPlus,
  Check,
  CheckCircle2,
  Circle,
  FileText,
  FilterX,
  Globe,
  Info,
  Languages,
  Loader2,
  Mic,
  Play,
  Search,
  Tag,
  Undo2,
  X,
} from "lucide-react";
import type {
  EditableCandidate,
  ErrorResponse,
  SourceFilter,
  TopicMode,
} from "../api/types";
import { ErrorAlert } from "./ErrorAlert";
import { EvidenceDiff } from "./EvidenceDiff";

export interface StepCandidatesProps {
  candidates: EditableCandidate[];
  warnings: string[];
  topicMode: TopicMode;
  selectedDomain: string | null;
  saveGlossaryEnabled: boolean;
  glossaryDomainName: string;
  isSubmitting?: boolean;
  submitError?: ErrorResponse | null;
  onToggleCandidate: (id: string) => void;
  onSelectBySource: (
    source: Exclude<SourceFilter, "all">,
    matchingIds?: string[]
  ) => void;
  onDeselectBySource: (source: SourceFilter, matchingIds?: string[]) => void;
  onRemoveVariant: (id: string, variant: string) => void;
  onUndoRemoveVariant: (id: string) => void;
  onToggleKeepEnglish: (id: string) => void;
  onSaveGlossaryEnabledChange: (value: boolean) => void;
  onGlossaryDomainNameChange: (name: string) => void;
  onBack: () => void;
  onSubmit: () => void;
  onRetry?: () => void;
}

const SOURCE_TABS: Array<{ key: SourceFilter; label: string }> = [
  { key: "all", label: "Tất cả" },
  { key: "wiki", label: "Wikipedia" },
  { key: "asr_raw", label: "Bản ghi thô" },
  { key: "doc", label: "Tài liệu" },
];

const SOURCE_LABELS: Record<Exclude<SourceFilter, "all">, string> = {
  wiki: "Wikipedia",
  asr_raw: "Bản ghi thô",
  doc: "Tài liệu",
};

function renderSourceBadge(source: string): JSX.Element {
  if (source === "wiki") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-primary/20 bg-primary-soft px-2.5 py-0.5 text-xs font-medium text-primary">
        <Globe
          className="h-3.5 w-3.5 shrink-0"
          strokeWidth={1.75}
          aria-hidden="true"
        />
        <span>Wikipedia</span>
      </span>
    );
  }
  if (source === "asr_raw") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-warning/25 bg-warning-soft px-2.5 py-0.5 text-xs font-medium text-warning">
        <Mic
          className="h-3.5 w-3.5 shrink-0"
          strokeWidth={1.75}
          aria-hidden="true"
        />
        <span>Bản ghi thô</span>
      </span>
    );
  }
  if (source === "doc") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-verified/25 bg-verified-soft px-2.5 py-0.5 text-xs font-medium text-verified">
        <FileText
          className="h-3.5 w-3.5 shrink-0"
          strokeWidth={1.75}
          aria-hidden="true"
        />
        <span>Tài liệu</span>
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-muted px-2.5 py-0.5 text-xs font-medium text-ink-muted">
      <Tag
        className="h-3.5 w-3.5 shrink-0"
        strokeWidth={1.75}
        aria-hidden="true"
      />
      <span>{source}</span>
    </span>
  );
}

export function StepCandidates({
  candidates,
  warnings,
  topicMode,
  saveGlossaryEnabled,
  glossaryDomainName,
  isSubmitting = false,
  submitError = null,
  onToggleCandidate,
  onSelectBySource,
  onDeselectBySource,
  onRemoveVariant,
  onUndoRemoveVariant,
  onToggleKeepEnglish,
  onSaveGlossaryEnabledChange,
  onGlossaryDomainNameChange,
  onBack,
  onSubmit,
  onRetry,
}: StepCandidatesProps): JSX.Element {
  const [activeSource, setActiveSource] = useState<SourceFilter>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const domainInputId = useId();
  const saveGlossaryCheckboxId = useId();

  const sourceCounts = useMemo(() => {
    const counts: Record<SourceFilter, number> = {
      all: candidates.length,
      wiki: 0,
      asr_raw: 0,
      doc: 0,
    };
    for (const item of candidates) {
      const src = item.candidate.term.source;
      if (src === "wiki" || src === "asr_raw" || src === "doc") {
        counts[src] += 1;
      }
    }
    return counts;
  }, [candidates]);

  const selectedCount = useMemo(
    () => candidates.reduce((acc, item) => acc + (item.selected ? 1 : 0), 0),
    [candidates]
  );

  const filteredCandidates = useMemo(() => {
    const normalizedQuery = searchQuery.trim().toLocaleLowerCase("vi");
    return candidates.filter((item) => {
      if (
        activeSource !== "all" &&
        item.candidate.term.source !== activeSource
      ) {
        return false;
      }
      if (!normalizedQuery) {
        return true;
      }
      const termMatch = item.candidate.term.term
        .toLocaleLowerCase("vi")
        .includes(normalizedQuery);
      if (termMatch) {
        return true;
      }
      const viMatch = (item.candidate.term.vi_equivalent ?? "")
        .toLocaleLowerCase("vi")
        .includes(normalizedQuery);
      if (viMatch) {
        return true;
      }
      return item.variants.some((variant) =>
        variant.toLocaleLowerCase("vi").includes(normalizedQuery)
      );
    });
  }, [candidates, activeSource, searchQuery]);

  const visibleIds = useMemo(
    () => filteredCandidates.map((item) => item.id),
    [filteredCandidates]
  );

  const visibleWikiIds = useMemo(
    () =>
      filteredCandidates
        .filter((item) => item.candidate.term.source === "wiki")
        .map((item) => item.id),
    [filteredCandidates]
  );

  const hasSelectedInVisible = useMemo(
    () => filteredCandidates.some((item) => item.selected),
    [filteredCandidates]
  );

  const isZeroSelectedFallback =
    selectedCount === 0 && topicMode === "new_topic";

  const primaryCtaLabel = isZeroSelectedFallback
    ? "Tiếp tục chuyển đổi (không dùng gói)"
    : "Bắt đầu chuyển đổi";

  const isDomainNameRequiredAndEmpty =
    saveGlossaryEnabled &&
    selectedCount > 0 &&
    glossaryDomainName.trim().length === 0;

  const isSubmitDisabled = isSubmitting || isDomainNameRequiredAndEmpty;

  const handleResetFilters = () => {
    setActiveSource("all");
    setSearchQuery("");
  };

  return (
    <section
      aria-labelledby="step-candidates-heading"
      className="mx-auto w-full max-w-5xl"
    >
      <div className="space-y-5 pb-32 scroll-pb-32">
        <header className="space-y-1.5">
          <h2
            id="step-candidates-heading"
            tabIndex={-1}
            className="font-serif text-2xl font-semibold tracking-tight text-ink focus:outline-none"
          >
            Duyệt thuật ngữ ứng viên
          </h2>
          <p className="text-sm text-ink-muted">
            Mọi thuật ngữ đều ở trạng thái chưa chọn sẵn. Hãy kiểm tra bằng
            chứng trong bài giảng trước khi tick chọn để đảm bảo độ chính xác.
          </p>
        </header>

        {warnings.length > 0 && (
          <div
            role="note"
            aria-label="Cảnh báo từ bước chuẩn bị"
            className="rounded-xl border border-warning/30 bg-warning-soft p-4 text-sm text-ink"
          >
            <div className="flex items-start gap-3">
              <AlertTriangle
                className="mt-0.5 h-5 w-5 shrink-0 text-warning"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <div className="min-w-0 flex-1 space-y-1">
                <p className="font-semibold text-warning">
                  Lưu ý từ bước chuẩn bị
                </p>
                <ul className="list-disc space-y-1 pl-4 text-ink">
                  {warnings.map((warning, idx) => (
                    <li key={`${idx}-${warning}`} className="wrap-anywhere">
                      {warning}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        )}

        {candidates.length > 0 && (
          <div className="space-y-3 rounded-xl border border-border bg-surface p-4 shadow-xs">
            <div
              role="group"
              aria-label="Lọc theo nguồn thuật ngữ"
              className="flex flex-wrap items-center gap-2"
            >
              {SOURCE_TABS.map((tab) => {
                const isActive = activeSource === tab.key;
                const count = sourceCounts[tab.key];
                return (
                  <button
                    key={tab.key}
                    type="button"
                    aria-pressed={isActive}
                    onClick={() => setActiveSource(tab.key)}
                    className={`inline-flex min-h-[44px] items-center gap-2 rounded-lg border px-3.5 py-2 text-sm font-medium transition-colors ${
                      isActive
                        ? "border-primary bg-primary-soft text-primary"
                        : "border-border bg-surface text-ink hover:bg-surface-muted"
                    }`}
                  >
                    <span>{tab.label}</span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs font-semibold tabular-nums ${
                        isActive
                          ? "bg-primary text-white"
                          : "bg-surface-muted text-ink-muted"
                      }`}
                    >
                      {count}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
              <div className="relative flex-1 lg:max-w-md">
                <Search
                  className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-ink-muted"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  aria-label="Tìm thuật ngữ hoặc biến thể"
                  placeholder="Tìm thuật ngữ, biến thể hoặc nghĩa tiếng Việt..."
                  className="min-h-[44px] w-full rounded-lg border border-border bg-surface py-2 pr-10 pl-9 text-sm text-ink placeholder:text-ink-muted focus-visible:border-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                />
                {searchQuery.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setSearchQuery("")}
                    aria-label="Xóa tìm kiếm"
                    className="absolute top-1/2 right-1.5 inline-flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-surface-muted hover:text-ink"
                  >
                    <X
                      className="h-4 w-4"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                  </button>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {activeSource === "all" ? (
                  <>
                    <button
                      type="button"
                      disabled={visibleWikiIds.length === 0}
                      onClick={() => onSelectBySource("wiki", visibleWikiIds)}
                      className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-primary/30 bg-primary-soft px-3.5 py-2 text-sm font-medium text-primary transition-colors hover:bg-primary hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <Globe
                        className="h-4 w-4 shrink-0"
                        strokeWidth={1.75}
                        aria-hidden="true"
                      />
                      <span className="tabular-nums">
                        {`Chọn tất cả Wikipedia (${visibleWikiIds.length})`}
                      </span>
                    </button>
                    <button
                      type="button"
                      disabled={selectedCount === 0}
                      onClick={() => onDeselectBySource("all")}
                      className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-border bg-surface px-3.5 py-2 text-sm font-medium text-ink transition-colors hover:bg-surface-muted disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <span>Bỏ chọn tất cả</span>
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      disabled={visibleIds.length === 0}
                      onClick={() => onSelectBySource(activeSource, visibleIds)}
                      className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-primary/30 bg-primary-soft px-3.5 py-2 text-sm font-medium text-primary transition-colors hover:bg-primary hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <span>{`Chọn tất cả ${SOURCE_LABELS[activeSource]}`}</span>
                    </button>
                    <button
                      type="button"
                      disabled={!hasSelectedInVisible}
                      onClick={() =>
                        onDeselectBySource(activeSource, visibleIds)
                      }
                      className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-border bg-surface px-3.5 py-2 text-sm font-medium text-ink transition-colors hover:bg-surface-muted disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <span>{`Bỏ chọn ${SOURCE_LABELS[activeSource]}`}</span>
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>
        )}

        {candidates.length === 0 ? (
          <div className="rounded-xl border border-border bg-surface p-8 text-center shadow-xs">
            <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-full bg-surface-muted text-ink-muted">
              <Info className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
            </div>
            <h3 className="mt-3 font-serif text-lg font-semibold text-ink">
              Không tìm thấy thuật ngữ ứng viên nào.
            </h3>
            <p className="mx-auto mt-1.5 max-w-md text-sm text-ink-muted">
              Bạn vẫn có thể tiếp tục chuyển đổi mà không cần gói thuật ngữ,
              hoặc quay lại bước Chủ đề để điều chỉnh tùy chọn.
            </p>
          </div>
        ) : filteredCandidates.length === 0 ? (
          <div className="rounded-xl border border-border bg-surface p-8 text-center shadow-xs">
            <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-full bg-surface-muted text-ink-muted">
              <FilterX
                className="h-5 w-5"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            </div>
            <p className="mt-3 text-sm font-medium text-ink">
              Không có thuật ngữ nào khớp với bộ lọc hiện tại.
            </p>
            <div className="mt-4">
              <button
                type="button"
                onClick={handleResetFilters}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-border bg-surface px-4 py-2 text-sm font-medium text-primary transition-colors hover:bg-primary-soft"
              >
                <FilterX
                  className="h-4 w-4 shrink-0"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
                <span>Xóa bộ lọc</span>
              </button>
            </div>
          </div>
        ) : (
          <div>
            <div
              aria-hidden="true"
              className="hidden rounded-t-xl border border-border bg-surface-muted/80 px-4 py-2.5 text-xs font-semibold tracking-wide text-ink-muted uppercase md:grid md:grid-cols-[44px_minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1.5fr)_minmax(0,1fr)] md:gap-3"
            >
              <span className="sr-only">Chọn</span>
              <span>Thuật ngữ</span>
              <span>Nguồn</span>
              <span>Biến thể</span>
              <span>Trạng thái &amp; Cờ</span>
            </div>

            <ul className="space-y-3 [&_input]:scroll-mb-32 [&_button]:scroll-mb-32 md:space-y-0 md:overflow-hidden md:rounded-b-xl md:border md:border-t-0 md:border-border md:bg-surface md:shadow-xs">
              {filteredCandidates.map((item) => {
                const { term, evidence, flags } = item.candidate;
                return (
                  <li
                    key={item.id}
                    className={`scroll-mb-32 rounded-xl border border-border transition-colors md:rounded-none md:border-0 md:border-b md:last:border-b-0 ${
                      item.selected
                        ? "bg-verified-soft/40"
                        : "bg-surface hover:bg-surface-muted/40"
                    }`}
                  >
                    <div className="grid grid-cols-[44px_minmax(0,1fr)] gap-3 p-4 md:grid-cols-[44px_minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1.5fr)_minmax(0,1fr)] md:items-start">
                      {/* Column 0: Checkbox */}
                      <div className="flex items-start justify-center">
                        <label className="inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-lg hover:bg-surface-muted/70">
                          <input
                            type="checkbox"
                            checked={item.selected}
                            onChange={() => onToggleCandidate(item.id)}
                            aria-label={`Chọn thuật ngữ ${term.term}`}
                            className="h-5 w-5 rounded border-border accent-[var(--color-primary)]"
                          />
                        </label>
                      </div>

                      {/* Column 1: Thuật ngữ */}
                      <div className="min-w-0 space-y-1.5">
                        <p className="font-semibold text-ink wrap-anywhere">
                          {term.term}
                        </p>
                        {term.vi_equivalent && (
                          <p className="text-sm text-ink-muted wrap-anywhere">
                            {term.vi_equivalent}
                          </p>
                        )}
                        <div>
                          <button
                            type="button"
                            aria-pressed={item.keepEnglish}
                            onClick={() => onToggleKeepEnglish(item.id)}
                            className={`inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors ${
                              item.keepEnglish
                                ? "border-primary/30 bg-primary-soft text-primary"
                                : "border-border bg-surface-muted text-ink-muted hover:text-ink"
                            }`}
                          >
                            {item.keepEnglish ? (
                              <Check
                                className="h-3.5 w-3.5 shrink-0"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                            ) : (
                              <Languages
                                className="h-3.5 w-3.5 shrink-0"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                            )}
                            <span>Giữ tiếng Anh</span>
                          </button>
                        </div>
                      </div>

                      {/* Column 2: Nguồn */}
                      <div className="col-span-2 min-w-0 space-y-1 md:col-span-1">
                        <span className="block text-xs font-medium text-ink-muted md:hidden">
                          Nguồn
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {renderSourceBadge(term.source)}
                        </div>
                        {term.source_title && (
                          <p className="text-xs text-ink-muted wrap-anywhere">
                            {term.source_title}
                          </p>
                        )}
                      </div>

                      {/* Column 3: Biến thể */}
                      <div className="col-span-2 min-w-0 space-y-1.5 md:col-span-1">
                        <span className="block text-xs font-medium text-ink-muted md:hidden">
                          Biến thể
                        </span>
                        <div className="flex flex-wrap items-center gap-2">
                          {item.variants.length > 0 ? (
                            item.variants.map((variant) => (
                              <span
                                key={variant}
                                className="inline-flex max-w-full items-center gap-1 rounded-full border border-border bg-surface-muted py-0.5 pr-1 pl-2.5 text-sm text-ink"
                              >
                                <span className="min-w-0 whitespace-nowrap truncate">
                                  {variant}
                                </span>
                                <button
                                  type="button"
                                  onClick={() =>
                                    onRemoveVariant(item.id, variant)
                                  }
                                  aria-label={`Gỡ biến thể ${variant}`}
                                  className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-ink-muted transition-colors hover:bg-danger-soft hover:text-danger"
                                >
                                  <X
                                    className="h-3.5 w-3.5"
                                    strokeWidth={1.75}
                                    aria-hidden="true"
                                  />
                                </button>
                              </span>
                            ))
                          ) : (
                            <span className="text-sm text-ink-muted">
                              Không có biến thể
                            </span>
                          )}

                          {item.removedVariants.length > 0 && (
                            <button
                              type="button"
                              onClick={() => onUndoRemoveVariant(item.id)}
                              className="inline-flex min-h-[32px] items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-primary transition-colors hover:bg-primary-soft"
                            >
                              <Undo2
                                className="h-3.5 w-3.5 shrink-0"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                              <span>Hoàn tác</span>
                            </button>
                          )}
                        </div>
                      </div>

                      {/* Column 4: Trạng thái & Cờ */}
                      <div className="col-span-2 min-w-0 space-y-1.5 md:col-span-1">
                        <span className="block text-xs font-medium text-ink-muted md:hidden">
                          Trạng thái &amp; Cờ
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {item.selected ? (
                            <span className="inline-flex items-center gap-1.5 rounded-full border border-verified/25 bg-verified-soft px-2.5 py-0.5 text-xs font-medium text-verified">
                              <CheckCircle2
                                className="h-3.5 w-3.5 shrink-0"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                              <span>Đã chọn</span>
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1.5 rounded-full border border-warning/25 bg-warning-soft px-2.5 py-0.5 text-xs font-medium text-warning">
                              <Circle
                                className="h-3.5 w-3.5 shrink-0"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                              <span>Chưa xác thực</span>
                            </span>
                          )}

                          {flags.map((flag, idx) => (
                            <span
                              key={`${idx}-${flag}`}
                              className="inline-flex items-center gap-1 rounded-full border border-warning/30 bg-warning-soft px-2.5 py-0.5 text-xs font-medium text-warning"
                            >
                              <AlertTriangle
                                className="h-3.5 w-3.5 shrink-0"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                              <span>{flag}</span>
                            </span>
                          ))}
                        </div>
                      </div>
                    </div>

                    {evidence.length > 0 && (
                      <div className="px-4 pb-4 md:pl-[68px]">
                        <EvidenceDiff
                          evidence={evidence}
                          canonicalTerm={term.term}
                          defaultOpenFirst={true}
                        />
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {isZeroSelectedFallback && (
          <div
            role="note"
            className="flex items-start gap-2.5 rounded-xl border border-primary/25 bg-primary-soft/60 p-3.5 text-sm text-ink"
          >
            <Info
              className="mt-0.5 h-4 w-4 shrink-0 text-primary"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <p>
              Bạn chưa chọn thuật ngữ nào — hệ thống sẽ chạy chuyển đổi không
              dùng gói thuật ngữ.
            </p>
          </div>
        )}

        {submitError && <ErrorAlert error={submitError} onRetry={onRetry} />}
      </div>

      {/* Sticky Bottom Action Bar */}
      <div className="sticky bottom-0 z-20 rounded-t-xl border border-b-0 border-border bg-white/95 px-4 py-4 shadow-[0_-4px_16px_rgba(28,25,23,0.06)] backdrop-blur-sm sm:px-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div className="min-w-0 space-y-2.5">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <span
                role="status"
                aria-atomic="true"
                className="text-sm font-semibold text-ink tabular-nums"
              >
                {`Đã chọn ${selectedCount} trên ${candidates.length} thuật ngữ`}
              </span>

              <label
                htmlFor={saveGlossaryCheckboxId}
                className={`inline-flex min-h-[44px] items-center gap-2 text-sm font-medium ${
                  selectedCount === 0 || isSubmitting
                    ? "cursor-not-allowed text-ink-muted opacity-60"
                    : "cursor-pointer text-ink"
                }`}
              >
                <input
                  id={saveGlossaryCheckboxId}
                  type="checkbox"
                  checked={saveGlossaryEnabled}
                  disabled={selectedCount === 0 || isSubmitting}
                  onChange={(e) =>
                    onSaveGlossaryEnabledChange(e.target.checked)
                  }
                  className="h-4 w-4 rounded border-border accent-[var(--color-primary)]"
                />
                <BookmarkPlus
                  className="h-4 w-4 shrink-0 text-primary"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
                <span>Lưu thành gói để dùng lại</span>
              </label>
            </div>

            {saveGlossaryEnabled && (
              <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-3">
                <label
                  htmlFor={domainInputId}
                  className="shrink-0 text-sm font-medium text-ink"
                >
                  Tên gói lĩnh vực
                </label>
                <div className="min-w-0 flex-1 sm:max-w-xs">
                  <input
                    id={domainInputId}
                    type="text"
                    value={glossaryDomainName}
                    disabled={isSubmitting || selectedCount === 0}
                    onChange={(e) => onGlossaryDomainNameChange(e.target.value)}
                    placeholder="Ví dụ: Kinh tế vĩ mô"
                    className="min-h-[44px] w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-muted focus-visible:border-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-60"
                  />
                  {isDomainNameRequiredAndEmpty && (
                    <p className="mt-1 text-xs text-warning">
                      Vui lòng nhập tên gói lĩnh vực để lưu.
                    </p>
                  )}
                </div>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-end gap-3">
            <button
              type="button"
              onClick={onBack}
              disabled={isSubmitting}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-border bg-surface px-4 py-2 text-sm font-medium text-ink transition-colors hover:bg-surface-muted disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ArrowLeft
                className="h-4 w-4 shrink-0"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span>Quay lại Chủ đề</span>
            </button>

            <button
              type="button"
              onClick={onSubmit}
              disabled={isSubmitDisabled}
              aria-busy={isSubmitting}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-lg bg-primary px-5 py-2 text-sm font-semibold text-white transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isSubmitting ? (
                <Loader2
                  className="h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
              ) : (
                <Play
                  className="h-4 w-4 shrink-0"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
              )}
              <span>{primaryCtaLabel}</span>
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
