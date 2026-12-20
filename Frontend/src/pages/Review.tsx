import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  AlignLeft,
  AudioLines,
  BarChart3,
  BookOpen,
  BookmarkPlus,
  Captions,
  CheckCircle2,
  ChevronRight,
  Clock,
  Edit3,
  Filter,
  Loader2,
  LogOut,
  RotateCcw,
  Save,
  Search,
  Sparkles,
  Undo2,
} from "lucide-react";
import { ApiClientError, toApiClientError } from "../api/client";
import type {
  ApiClient,
  ParagraphDTO,
  ReplacementDTO,
  ResultResponse,
  SegmentDTO,
  SuspiciousItemDTO,
  TermCorrectionSuggestionDTO,
} from "../api/types";
import {
  AudioWaveformPlayer,
  formatAudioTime,
} from "../components/AudioWaveformPlayer";
import { ErrorAlert } from "../components/ErrorAlert";

export interface ReviewProps {
  api: Pick<
    ApiClient,
    | "updateEdits"
    | "getAudioUrl"
    | "getDownloadUrl"
    | "deleteSession"
    | "saveGlossaryTerms"
  >;
  sessionId: string;
  filename?: string;
  initialResult: ResultResponse;
  onEndSession: () => void | Promise<void>;
  onEvaluateSession?: (sessionId: string, filename: string) => void;
}

type ReviewTab = "subtitles" | "reading" | "terms" | "summary";

const SUSPICIOUS_REASON_LABELS: Record<string, string> = {
  low_asr_prob: "Độ tin cậy ASR thấp",
  unresolved_signal: "Từ lạ chưa rõ",
  llm_fallback: "Fallback trước LLM",
};

function formatSuspiciousReason(reason: string): string {
  return SUSPICIOUS_REASON_LABELS[reason] ?? reason;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function replaceOccurrence(text: string, from: string, to: string): string {
  if (!from) return text;
  if (text.includes(from)) {
    return text.replace(from, to);
  }
  const regex = new RegExp(escapeRegExp(from), "i");
  return text.replace(regex, to);
}

export function Review({
  api,
  sessionId,
  filename,
  initialResult,
  onEndSession,
  onEvaluateSession,
}: ReviewProps) {
  const [segments, setSegments] = useState<SegmentDTO[]>(() =>
    initialResult.processed.map((s) => ({ ...s }))
  );
  const [paragraphs, setParagraphs] = useState<ParagraphDTO[]>(() =>
    initialResult.paragraphs.map((p) => ({ ...p }))
  );
  const [isDirty, setIsDirty] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<ApiClientError | null>(null);

  const [activeTab, setActiveTab] = useState<ReviewTab>("subtitles");
  const [currentTime, setCurrentTime] = useState(0);
  const [termFilter, setTermFilter] = useState("");
  const [revertedKeys, setRevertedKeys] = useState<Record<string, boolean>>({});
  const [showOnlySuspicious, setShowOnlySuspicious] = useState(false);
  const [suspiciousCursor, setSuspiciousCursor] = useState(-1);

  const [pendingSuggestions, setPendingSuggestions] = useState<
    TermCorrectionSuggestionDTO[]
  >([]);
  const [selectedSuggestionIndices, setSelectedSuggestionIndices] = useState<
    Record<number, boolean>
  >({});
  const [suggestedDomain, setSuggestedDomain] = useState("");
  const [isSavingGlossary, setIsSavingGlossary] = useState(false);
  const [glossarySaveError, setGlossarySaveError] =
    useState<ApiClientError | null>(null);
  const [glossarySavedMessage, setGlossarySavedMessage] = useState<
    string | null
  >(null);

  const [confirmingEnd, setConfirmingEnd] = useState(false);
  const [isEndingSession, setIsEndingSession] = useState(false);
  const [endError, setEndError] = useState<ApiClientError | null>(null);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const segmentRowRefs = useRef<Map<number, HTMLLIElement>>(new Map());
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Warn user when leaving page with unsaved changes
  useEffect(() => {
    if (!isDirty) return;
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [isDirty]);

  const rawById = useMemo(() => {
    const map = new Map<number, SegmentDTO>();
    for (const seg of initialResult.raw) {
      map.set(seg.id, seg);
    }
    return map;
  }, [initialResult.raw]);

  const segmentById = useMemo(() => {
    const map = new Map<number, SegmentDTO>();
    for (const seg of segments) {
      map.set(seg.id, seg);
    }
    return map;
  }, [segments]);

  const audioUrl = useMemo(
    () => api.getAudioUrl(sessionId),
    [api, sessionId]
  );

  const seekTo = useCallback(
    (targetTime: number) => {
      const clamped =
        initialResult.duration > 0
          ? Math.min(initialResult.duration, Math.max(0, targetTime))
          : Math.max(0, targetTime);
      if (audioRef.current) {
        audioRef.current.currentTime = clamped;
      }
      setCurrentTime(clamped);
    },
    [initialResult.duration]
  );

  const handleSegmentTextChange = useCallback((id: number, nextText: string) => {
    setSegments((prev) =>
      prev.map((seg) =>
        seg.id === id
          ? {
              ...seg,
              text: nextText,
            }
          : seg
      )
    );
    setIsDirty(true);
    setSaveError(null);
  }, []);

  const handleParagraphTextChange = useCallback(
    (index: number, nextText: string) => {
      setParagraphs((prev) =>
        prev.map((p, idx) =>
          idx === index
            ? {
                ...p,
                text: nextText,
              }
            : p
        )
      );
      setIsDirty(true);
      setSaveError(null);
    },
    []
  );

  const handleToggleRevertReplacement = useCallback(
    (rep: ReplacementDTO, key: string) => {
      const currentlyReverted = Boolean(revertedKeys[key]);
      const fromText = currentlyReverted ? rep.original : rep.replaced;
      const toText = currentlyReverted ? rep.replaced : rep.original;

      setSegments((prev) =>
        prev.map((seg) =>
          seg.id === rep.segment_id
            ? {
                ...seg,
                text: replaceOccurrence(seg.text, fromText, toText),
              }
            : seg
        )
      );
      setRevertedKeys((prev) => ({ ...prev, [key]: !currentlyReverted }));
      setIsDirty(true);
      setSaveError(null);
    },
    [revertedKeys]
  );

  const handleSave = useCallback(async () => {
    if (isSaving) return;
    setIsSaving(true);
    setSaveError(null);
    try {
      const res = await api.updateEdits(sessionId, {
        segments,
        paragraphs,
      });
      if (!mountedRef.current) return;
      if (Array.isArray(res.segments) && res.segments.length > 0) {
        setSegments(res.segments.map((s) => ({ ...s })));
      }
      if (Array.isArray(res.paragraphs)) {
        setParagraphs(res.paragraphs.map((p) => ({ ...p })));
      }
      setIsDirty(false);
      if (
        Array.isArray(res.suggested_terms) &&
        res.suggested_terms.length > 0
      ) {
        const nextSelected: Record<number, boolean> = {};
        res.suggested_terms.forEach((_, idx) => {
          nextSelected[idx] = true;
        });
        setPendingSuggestions(res.suggested_terms);
        setSelectedSuggestionIndices(nextSelected);
        setSuggestedDomain(
          res.suggested_domain ||
            initialResult.detected_topic?.domain_slug ||
            ""
        );
        setGlossarySaveError(null);
        setGlossarySavedMessage(null);
      } else {
        setPendingSuggestions([]);
        setSelectedSuggestionIndices({});
      }
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setSaveError(toApiClientError(err));
    } finally {
      if (mountedRef.current) {
        setIsSaving(false);
      }
    }
  }, [
    api,
    initialResult.detected_topic?.domain_slug,
    isSaving,
    paragraphs,
    segments,
    sessionId,
  ]);

  const handleConfirmEndSession = useCallback(async () => {
    if (isEndingSession) return;
    setIsEndingSession(true);
    setEndError(null);
    try {
      await api.deleteSession(sessionId);
      if (!mountedRef.current) return;
      setIsDirty(false);
      await onEndSession();
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setEndError(toApiClientError(err));
    } finally {
      if (mountedRef.current) {
        setIsEndingSession(false);
      }
    }
  }, [api, isEndingSession, onEndSession, sessionId]);

  const suspiciousItems = useMemo(
    () => initialResult.suspicious ?? [],
    [initialResult.suspicious]
  );

  const suspiciousBySegmentId = useMemo(() => {
    const map = new Map<number, SuspiciousItemDTO[]>();
    for (const item of suspiciousItems) {
      const list = map.get(item.segment_id);
      if (list) {
        list.push(item);
      } else {
        map.set(item.segment_id, [item]);
      }
    }
    return map;
  }, [suspiciousItems]);

  const displayedSegments = useMemo(() => {
    if (!showOnlySuspicious || suspiciousItems.length === 0) {
      return segments;
    }
    return segments.filter((seg) => suspiciousBySegmentId.has(seg.id));
  }, [
    segments,
    showOnlySuspicious,
    suspiciousBySegmentId,
    suspiciousItems.length,
  ]);

  const selectedSuggestedTerms = useMemo(
    () =>
      pendingSuggestions.filter((_, idx) =>
        Boolean(selectedSuggestionIndices[idx])
      ),
    [pendingSuggestions, selectedSuggestionIndices]
  );

  const handleSuspiciousCardClick = useCallback(() => {
    if (suspiciousItems.length === 0) return;
    if (activeTab !== "subtitles") {
      setActiveTab("subtitles");
      setShowOnlySuspicious(true);
    } else {
      setShowOnlySuspicious((prev) => !prev);
    }
  }, [activeTab, suspiciousItems.length]);

  const handleJumpNextSuspicious = useCallback(() => {
    if (suspiciousItems.length === 0) return;
    const nextIdx = (suspiciousCursor + 1) % suspiciousItems.length;
    const target = suspiciousItems[nextIdx];
    setSuspiciousCursor(nextIdx);
    seekTo(target.start);
    const rowEl = segmentRowRefs.current.get(target.segment_id);
    rowEl?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [seekTo, suspiciousCursor, suspiciousItems]);

  const handleSaveGlossarySuggestions = useCallback(async () => {
    if (isSavingGlossary || !api.saveGlossaryTerms) return;
    const domain = suggestedDomain.trim();
    if (!domain || selectedSuggestedTerms.length === 0) return;

    setIsSavingGlossary(true);
    setGlossarySaveError(null);
    try {
      const res = await api.saveGlossaryTerms(domain, {
        terms: selectedSuggestedTerms.map((item) => ({
          original: item.original,
          term: item.replacement,
          keep_english: item.keep_english,
        })),
      });
      if (!mountedRef.current) return;
      setGlossarySavedMessage(
        `Đã lưu ${res.saved_count} thuật ngữ vào gói ${res.domain}`
      );
      setPendingSuggestions([]);
      setSelectedSuggestionIndices({});
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setGlossarySaveError(toApiClientError(err));
    } finally {
      if (mountedRef.current) {
        setIsSavingGlossary(false);
      }
    }
  }, [api, isSavingGlossary, selectedSuggestedTerms, suggestedDomain]);

  const handleDismissSuggestions = useCallback(() => {
    setPendingSuggestions([]);
    setSelectedSuggestionIndices({});
    setGlossarySaveError(null);
  }, []);

  const filteredReplacements = useMemo(() => {
    const query = termFilter.trim().toLocaleLowerCase("vi");
    return initialResult.replacements
      .map((rep, idx) => ({
        rep,
        key: `${rep.segment_id}-${rep.original}-${rep.replaced}-${idx}`,
      }))
      .filter(({ rep }) => {
        if (!query) return true;
        return (
          rep.original.toLocaleLowerCase("vi").includes(query) ||
          rep.replaced.toLocaleLowerCase("vi").includes(query)
        );
      });
  }, [initialResult.replacements, termFilter]);

  const tabItems: Array<{
    id: ReviewTab;
    label: string;
    icon: typeof Captions;
  }> = [
    { id: "subtitles", label: "Phụ đề", icon: Captions },
    { id: "reading", label: "Bản đọc", icon: AlignLeft },
    {
      id: "terms",
      label: `Thuật ngữ đã thay (${initialResult.replacements.length})`,
      icon: Sparkles,
    },
    { id: "summary", label: "Tóm tắt & Mục lục", icon: BookOpen },
  ];

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 font-sans text-on-surface">
      {/* Sticky / Top Audio Studio Panel */}
      <section
        aria-label="Bản ghi âm thanh và xuất tệp"
        className="sticky top-2 z-20 flex flex-col gap-4 rounded-xl border border-card-border bg-card-surface/95 p-5 shadow-lg backdrop-blur-sm sm:p-6"
      >
        {/* Top Metadata & Save Strip */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-amber-border bg-amber-tint text-primary">
              <AudioLines className="h-4 w-4" aria-hidden="true" />
            </span>
            <h1 className="text-lg font-semibold tracking-tight text-on-surface break-all sm:text-xl">
              {filename ?? "Review Studio"}
            </h1>
            <span className="rounded-md border border-card-border bg-surface-elevated px-2 py-0.5 font-mono text-xs text-on-surface-variant">
              Offline
            </span>
            {initialResult.detected_topic?.domain_label?.trim() && (
              <span
                title={initialResult.detected_topic.topic_summary || undefined}
                className="inline-flex items-center gap-1 rounded-md border border-amber-border bg-amber-tint px-2 py-0.5 text-xs font-medium text-on-amber-tint"
              >
                Chủ đề: {initialResult.detected_topic.domain_label}
              </span>
            )}
            {initialResult.duration > 0 &&
              typeof initialResult.rtf.total === "number" &&
              Number.isFinite(initialResult.rtf.total) &&
              initialResult.rtf.total > 0 && (() => {
                const fmtSec = (sec: number) =>
                  sec >= 60
                    ? `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`
                    : `${sec.toFixed(1)}s`;
                const labels: Record<string, string> = {
                  preprocess: "Tiền xử lý",
                  asr: "ASR",
                  asr_pass1: "ASR lượt 1",
                  glossary: "Glossary",
                  asr_pass2: "ASR lượt 2",
                  rule_matching: "Sửa luật",
                  llm: "LLM",
                  export: "Xuất tệp",
                  total: "Tổng cộng",
                };
                const order = [
                  "preprocess",
                  "asr",
                  "asr_pass1",
                  "glossary",
                  "asr_pass2",
                  "rule_matching",
                  "llm",
                  "export",
                  "total",
                ];
                const entries = order
                  .filter(
                    (k) =>
                      typeof initialResult.rtf[k] === "number" &&
                      Number.isFinite(initialResult.rtf[k]),
                  )
                  .map((k) => ({
                    key: k,
                    label: labels[k] ?? k,
                    sec: initialResult.rtf[k] * initialResult.duration,
                    rtf: initialResult.rtf[k],
                  }));
                const totalSec = initialResult.rtf.total * initialResult.duration;
                return (
                  <details className="relative">
                    <summary
                      className="cursor-pointer list-none rounded-md border border-card-border bg-surface-elevated px-2 py-0.5 font-mono text-xs text-on-surface-variant hover:border-amber-border hover:text-on-surface"
                      title={`Bấm để xem chi tiết từng thành phần (thời lượng gốc: ${fmtSec(initialResult.duration)})`}
                    >
                      Hoàn thành: {fmtSec(totalSec)} (RTF {initialResult.rtf.total.toFixed(3)})
                    </summary>
                    <div className="absolute left-0 top-full z-30 mt-1.5 min-w-[240px] rounded-lg border border-card-border bg-card-surface p-2.5 shadow-xl">
                      <div className="mb-1.5 text-[11px] font-medium text-on-surface-variant">
                        Thời gian từng thành phần
                      </div>
                      <dl className="space-y-1 font-mono text-xs">
                        {entries.map((item) => (
                          <div
                            key={item.key}
                            className={`flex items-center justify-between gap-4 ${
                              item.key === "total"
                                ? "mt-1 border-t border-card-border pt-1 font-semibold text-on-surface"
                                : "text-on-surface-variant"
                            }`}
                          >
                            <dt>{item.label}</dt>
                            <dd>
                              {fmtSec(item.sec)} ({item.rtf.toFixed(3)})
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                  </details>
                );
              })()}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2.5">
            <span
              role="status"
              aria-live="polite"
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium ${
                isDirty
                  ? "border-error bg-error-container text-on-error-container"
                  : "border-secondary-blue-border bg-secondary-blue-soft text-secondary-blue"
              }`}
            >
              {isDirty ? (
                <>
                  <Edit3 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>Chưa lưu thay đổi</span>
                </>
              ) : (
                <>
                  <CheckCircle2
                    className="h-3.5 w-3.5 shrink-0"
                    aria-hidden="true"
                  />
                  <span>Đã lưu</span>
                </>
              )}
            </span>

            {onEvaluateSession && (
              <button
                type="button"
                onClick={() => onEvaluateSession(sessionId, filename ?? "")}
                className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-lg border border-card-border bg-surface-elevated px-3.5 py-2 text-sm font-medium text-on-surface transition-colors hover:border-amber-border hover:bg-amber-tint hover:text-on-amber-tint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              >
                <BarChart3 className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>Đánh giá phiên này</span>
              </button>
            )}

            <button
              type="button"
              disabled={isSaving}
              onClick={() => {
                void handleSave();
              }}
              className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:cursor-not-allowed disabled:opacity-60"
            >
              {isSaving ? (
                <Loader2
                  className="h-4 w-4 shrink-0 animate-spin"
                  aria-hidden="true"
                />
              ) : (
                <Save className="h-4 w-4 shrink-0" aria-hidden="true" />
              )}
              <span>{isSaving ? "Đang lưu..." : "Lưu chỉnh sửa"}</span>
            </button>

            <button
              type="button"
              disabled={isEndingSession}
              onClick={() => {
                setConfirmingEnd(true);
                setEndError(null);
              }}
              className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-lg border border-card-border bg-surface-elevated px-3.5 py-2 text-sm font-medium text-on-surface-variant transition-colors hover:border-error hover:bg-error-container hover:text-on-error-container focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-error disabled:cursor-not-allowed disabled:opacity-60"
            >
              <LogOut className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>Thoát phiên</span>
            </button>
          </div>
        </div>

        {confirmingEnd && (
          <div className="flex flex-col gap-3 rounded-xl border border-error bg-error-container p-4 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm font-medium text-on-error-container">
              {isDirty
                ? "Bạn đang có thay đổi chưa lưu. Xác nhận xóa tệp tạm của phiên này và thoát?"
                : "Xóa tệp tạm của phiên này và thoát?"}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={isEndingSession}
                onClick={() => {
                  void handleConfirmEndSession();
                }}
                className="inline-flex min-h-[40px] items-center justify-center rounded-lg bg-error px-4 py-2 text-sm font-semibold text-on-primary transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isEndingSession ? "Đang kết thúc..." : "Xác nhận kết thúc"}
              </button>
              <button
                type="button"
                disabled={isEndingSession}
                onClick={() => {
                  setConfirmingEnd(false);
                  setEndError(null);
                }}
                className="inline-flex min-h-[40px] items-center justify-center rounded-lg border border-card-border bg-card-surface px-4 py-2 text-sm font-medium text-on-surface transition-colors hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-60"
              >
                Hủy
              </button>
            </div>
          </div>
        )}

        {saveError && (
          <ErrorAlert
            message_vi={saveError.message_vi}
            hint_vi={saveError.hint_vi}
            onRetry={() => {
              void handleSave();
            }}
          />
        )}

        <AudioWaveformPlayer
          audioRef={audioRef}
          audioUrl={audioUrl}
          sessionId={sessionId}
          duration={initialResult.duration}
          currentTime={currentTime}
          onTimeUpdate={setCurrentTime}
          onSeek={seekTo}
          getDownloadUrl={api.getDownloadUrl}
          files={initialResult.files}
        />
      </section>

      {/* Post-save Cumulative Memory Confirmation Banner */}
      {pendingSuggestions.length > 0 && (
        <section
          aria-label="Gợi ý lưu vào bộ nhớ lĩnh vực"
          className="flex flex-col gap-3 rounded-xl border border-amber-border bg-card-surface p-4 sm:p-5"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex items-center gap-2">
              <BookmarkPlus
                className="h-4 w-4 shrink-0 text-primary"
                aria-hidden="true"
              />
              <h2 className="text-sm font-semibold text-on-surface">
                Lưu thuật ngữ vừa sửa vào bộ nhớ lĩnh vực?
              </h2>
            </div>
            <button
              type="button"
              onClick={handleDismissSuggestions}
              disabled={isSavingGlossary}
              className="rounded-md px-2 py-1 text-xs font-medium text-on-surface-variant transition-colors hover:bg-surface-elevated hover:text-on-surface disabled:opacity-60"
            >
              Bỏ qua
            </button>
          </div>

          <ul className="flex flex-col gap-2">
            {pendingSuggestions.map((item, idx) => {
              const checked = Boolean(selectedSuggestionIndices[idx]);
              return (
                <li key={`${item.original}-${item.replacement}-${idx}`}>
                  <label className="flex cursor-pointer flex-wrap items-center gap-2 rounded-lg border border-card-border bg-surface px-3 py-2 text-sm hover:border-amber-border">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setSelectedSuggestionIndices((prev) => ({
                          ...prev,
                          [idx]: !prev[idx],
                        }))
                      }
                      className="h-4 w-4 rounded border-card-border accent-primary"
                    />
                    <span className="text-on-surface-variant">
                      {item.original}
                    </span>
                    <span className="text-on-surface-variant" aria-hidden="true">
                      →
                    </span>
                    <span className="font-semibold text-on-amber-tint">
                      {item.replacement}
                    </span>
                    {item.occurrences > 1 && (
                      <span className="rounded bg-surface-elevated px-1.5 py-0.5 font-mono text-xs text-on-surface-variant">
                        {item.occurrences} lần
                      </span>
                    )}
                  </label>
                </li>
              );
            })}
          </ul>

          {glossarySaveError && (
            <ErrorAlert
              message_vi={glossarySaveError.message_vi}
              hint_vi={glossarySaveError.hint_vi}
            />
          )}

          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="flex flex-col gap-1">
              <label
                htmlFor="suggested-domain-input"
                className="text-xs font-medium text-on-surface-variant"
              >
                Gói lĩnh vực
              </label>
              <input
                id="suggested-domain-input"
                type="text"
                value={suggestedDomain}
                onChange={(e) => setSuggestedDomain(e.target.value)}
                placeholder="vd: ai, medicine, logistics..."
                className="w-56 rounded-lg border border-card-border bg-surface px-3 py-1.5 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
              />
            </div>

            <button
              type="button"
              disabled={
                isSavingGlossary ||
                !api.saveGlossaryTerms ||
                !suggestedDomain.trim() ||
                selectedSuggestedTerms.length === 0
              }
              onClick={() => {
                void handleSaveGlossarySuggestions();
              }}
              className="inline-flex min-h-[38px] items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:cursor-not-allowed disabled:opacity-60"
            >
              {isSavingGlossary ? (
                <Loader2
                  className="h-4 w-4 shrink-0 animate-spin"
                  aria-hidden="true"
                />
              ) : (
                <BookmarkPlus className="h-4 w-4 shrink-0" aria-hidden="true" />
              )}
              <span>
                {isSavingGlossary
                  ? "Đang lưu..."
                  : "Lưu vào bộ nhớ lĩnh vực"}
              </span>
            </button>
          </div>
        </section>
      )}

      {glossarySavedMessage && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl border border-secondary-blue-border bg-secondary-blue-soft px-4 py-3 text-sm font-medium text-secondary-blue"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{glossarySavedMessage}</span>
        </div>
      )}

      {/* 5 Stitch Metric Summary Cards */}
      <section aria-label="Thống kê bản ghi">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-5">
          <div className="flex flex-col gap-1 rounded-xl border border-card-border bg-card-surface p-4">
            <dt className="text-xs font-medium text-on-surface-variant">
              Thời lượng
            </dt>
            <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
              {formatAudioTime(initialResult.duration)}
            </dd>
          </div>

          <div className="flex flex-col gap-1 rounded-xl border border-card-border bg-card-surface p-4">
            <dt className="text-xs font-medium text-on-surface-variant">
              Số câu
            </dt>
            <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
              {segments.length}
            </dd>
          </div>

          <div className="flex flex-col gap-1 rounded-xl border border-card-border bg-card-surface p-4">
            <dt className="text-xs font-medium text-on-surface-variant">
              Đoạn văn
            </dt>
            <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
              {paragraphs.length}
            </dd>
          </div>

          <div className="flex flex-col gap-1 rounded-xl border border-amber-border bg-card-surface p-4">
            <dt className="flex items-center gap-1.5 text-xs font-medium text-on-amber-tint">
              <span
                className="h-2 w-2 rounded-full bg-primary"
                aria-hidden="true"
              />
              <span>Thuật ngữ chuẩn hóa</span>
            </dt>
            <dd className="font-mono text-2xl font-bold text-primary tabular-nums">
              {initialResult.replacements.length}
            </dd>
          </div>

          <div
            className={`flex flex-col gap-1 rounded-xl border bg-card-surface p-4 transition-colors ${
              suspiciousItems.length > 0
                ? "border-amber-border hover:bg-amber-tint/40"
                : "border-card-border"
            }`}
          >
            <dt className="flex items-center gap-1.5 text-xs font-medium text-on-surface-variant">
              <AlertTriangle
                className={`h-3.5 w-3.5 shrink-0 ${
                  suspiciousItems.length > 0
                    ? "text-on-amber-tint"
                    : "text-on-surface-variant"
                }`}
                aria-hidden="true"
              />
              <span>Chỗ nghi ngờ</span>
            </dt>
            <dd>
              <button
                type="button"
                disabled={suspiciousItems.length === 0}
                onClick={handleSuspiciousCardClick}
                aria-label={`Lọc chỗ nghi ngờ (${suspiciousItems.length})`}
                className={`w-full rounded-md text-left font-mono text-2xl font-bold tabular-nums focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:cursor-default ${
                  suspiciousItems.length > 0
                    ? "text-on-amber-tint"
                    : "text-on-surface"
                }`}
              >
                <span>{suspiciousItems.length}</span>
              </button>
            </dd>
          </div>
        </dl>
      </section>

      {/* Warnings callout */}
      {initialResult.warnings.length > 0 && (
        <section
          aria-label="Lưu ý khi xử lý"
          className="rounded-xl border border-amber-border bg-amber-tint p-4 text-on-surface"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle
              className="mt-0.5 h-5 w-5 shrink-0 text-on-amber-tint"
              aria-hidden="true"
            />
            <div className="min-w-0 flex-1 space-y-1.5">
              <h2 className="text-sm font-semibold text-on-amber-tint">
                Lưu ý trong quá trình xử lý
              </h2>
              <ul className="list-disc space-y-1 pl-4 text-sm text-on-surface">
                {initialResult.warnings.map((warning, idx) => (
                  <li key={`${idx}-${warning}`} className="wrap-anywhere">
                    {warning}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </section>
      )}

      {/* Underline Workspace Tabs */}
      <div
        role="tablist"
        aria-label="Chế độ xem Review Studio"
        className="flex flex-wrap items-center gap-4 border-b border-card-border"
      >
        {tabItems.map((tab) => {
          const Icon = tab.icon;
          const isSelected = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              role="tab"
              type="button"
              aria-selected={isSelected}
              onClick={() => setActiveTab(tab.id)}
              className={`inline-flex items-center gap-1.5 border-b-2 px-2 py-2.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                isSelected
                  ? "border-primary text-on-surface"
                  : "border-transparent text-on-surface-variant hover:text-on-surface"
              }`}
            >
              <Icon
                className={`h-4 w-4 shrink-0 ${
                  isSelected ? "text-primary" : "text-on-surface-variant"
                }`}
                aria-hidden="true"
              />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* Tab 1: Phụ đề (Side-by-side raw vs processed) */}
      {activeTab === "subtitles" && (
        <section
          role="tabpanel"
          aria-label="Đối chiếu và chỉnh sửa phụ đề"
          className="overflow-hidden rounded-xl border border-card-border bg-card-surface"
        >
          {suspiciousItems.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-card-border bg-surface-elevated/60 px-4 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  aria-pressed={showOnlySuspicious}
                  onClick={() => setShowOnlySuspicious((prev) => !prev)}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                    showOnlySuspicious
                      ? "border-primary bg-amber-tint text-on-amber-tint"
                      : "border-card-border bg-surface text-on-surface-variant hover:text-on-surface"
                  }`}
                >
                  <Filter className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>Chỉ xem chỗ nghi ngờ ({suspiciousItems.length})</span>
                </button>

                <button
                  type="button"
                  onClick={handleJumpNextSuspicious}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-card-border bg-surface px-3 py-1.5 text-xs font-medium text-on-surface transition-colors hover:border-amber-border hover:bg-amber-tint hover:text-on-amber-tint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                >
                  <span>Chỗ nghi ngờ tiếp theo</span>
                  <ChevronRight
                    className="h-3.5 w-3.5 shrink-0"
                    aria-hidden="true"
                  />
                </button>
              </div>
            </div>
          )}

          <div className="hidden border-b border-card-border bg-surface px-4 py-3 text-xs font-semibold tracking-wide text-on-surface-variant uppercase md:grid md:grid-cols-2 md:gap-4">
            <span>ASR gốc</span>
            <span>Đã xử lý (có thể chỉnh sửa)</span>
          </div>

          {displayedSegments.length === 0 ? (
            <p className="p-8 text-center text-sm text-on-surface-variant">
              Chưa có dữ liệu phụ đề cho phiên này.
            </p>
          ) : (
            <ul className="divide-y divide-card-border">
              {displayedSegments.map((seg) => {
                const rawSeg = rawById.get(seg.id);
                const isActive =
                  currentTime >= seg.start && currentTime < seg.end;
                const segSuspicious = suspiciousBySegmentId.get(seg.id) ?? [];
                const hasSuspicious = segSuspicious.length > 0;

                return (
                  <li
                    key={seg.id}
                    ref={(el) => {
                      if (el) {
                        segmentRowRefs.current.set(seg.id, el);
                      } else {
                        segmentRowRefs.current.delete(seg.id);
                      }
                    }}
                    data-segment-row
                    data-active={String(isActive)}
                    data-suspicious={String(hasSuspicious)}
                    onClick={(e) => {
                      const tag = (e.target as HTMLElement).tagName;
                      if (tag !== "TEXTAREA" && tag !== "INPUT") {
                        seekTo(seg.start);
                      }
                    }}
                    className={`cursor-pointer border-l-2 p-4 transition-colors ${
                      isActive
                        ? "border-l-primary bg-amber-tint"
                        : hasSuspicious
                          ? "border-l-amber-border bg-amber-tint/30 hover:bg-amber-tint/50"
                          : "border-l-transparent bg-card-surface hover:bg-surface-elevated/60"
                    }`}
                  >
                    <div className="mb-2 flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          seekTo(seg.start);
                        }}
                        className="inline-flex items-center gap-1.5 rounded-md border border-card-border bg-surface px-2 py-0.5 font-mono text-xs text-primary tabular-nums transition-colors hover:border-amber-border hover:bg-amber-tint"
                        title="Nhấn để nhảy tới mốc thời gian này"
                      >
                        <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span>
                          {formatAudioTime(seg.start)} –{" "}
                          {formatAudioTime(seg.end)}
                        </span>
                      </button>
                      <span className="font-mono text-xs text-on-surface-variant tabular-nums">
                        #{seg.id}
                      </span>
                    </div>

                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 md:gap-4">
                      {/* Left: ASR gốc */}
                      <div className="flex flex-col gap-1">
                        <span className="text-xs font-medium text-on-surface-variant md:hidden">
                          ASR gốc
                        </span>
                        <p className="rounded-lg border border-card-border bg-surface px-3 py-2 text-sm leading-relaxed text-on-surface-variant wrap-anywhere">
                          {rawSeg?.text ?? "—"}
                        </p>
                      </div>

                      {/* Right: Đã xử lý */}
                      <div className="flex flex-col gap-1">
                        <span className="text-xs font-medium text-on-amber-tint md:hidden">
                          Đã xử lý
                        </span>
                        <textarea
                          rows={2}
                          value={seg.text}
                          aria-label={`Chỉnh sửa phụ đề câu ${seg.id}`}
                          onClick={(e) => e.stopPropagation()}
                          onChange={(e) =>
                            handleSegmentTextChange(seg.id, e.target.value)
                          }
                          className="w-full resize-y rounded-lg border border-card-border bg-surface px-3 py-2 text-sm leading-relaxed text-on-surface transition-colors focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
                        />
                      </div>
                    </div>

                    {hasSuspicious && (
                      <div className="mt-2.5 flex flex-wrap items-center gap-2">
                        {segSuspicious.map((item, idx) => (
                          <button
                            key={`${item.segment_id}-${item.start}-${item.text}-${idx}`}
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              seekTo(item.start);
                            }}
                            title={`Nhảy tới ${formatAudioTime(item.start)}`}
                            className="inline-flex items-center gap-1.5 rounded-md border border-amber-border bg-amber-tint px-2.5 py-1 text-xs text-on-amber-tint transition-colors hover:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                          >
                            <AlertTriangle
                              className="h-3 w-3 shrink-0"
                              aria-hidden="true"
                            />
                            <span className="font-semibold">{item.text}</span>
                            <span className="opacity-85">
                              · {formatSuspiciousReason(item.reason)}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      )}

      {/* Tab 2: Bản đọc (Editable reading paragraphs) */}
      {activeTab === "reading" && (
        <section
          role="tabpanel"
          aria-label="Chỉnh sửa bản đọc"
          className="flex flex-col gap-4 rounded-xl border border-card-border bg-card-surface p-5 sm:p-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-card-border pb-3">
            <h2 className="text-base font-semibold text-on-surface">
              Bản đọc liên mạch
            </h2>
            <p className="text-xs text-on-surface-variant">
              Chỉnh sửa bản đọc độc lập với phụ đề và tự cập nhật khi tải tệp{" "}
              <span className="font-mono text-on-surface">.TXT</span> /{" "}
              <span className="font-mono text-on-surface">.DOCX</span>.
            </p>
          </div>

          {paragraphs.length === 0 ? (
            <p className="py-6 text-center text-sm text-on-surface-variant">
              Chưa có đoạn bản đọc nào.
            </p>
          ) : (
            <div className="flex flex-col gap-4">
              {paragraphs.map((para, idx) => (
                <div
                  key={`${para.start}-${para.end}-${idx}`}
                  className="flex flex-col gap-2 rounded-lg border border-card-border bg-surface p-4"
                >
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => seekTo(para.start)}
                      className="inline-flex items-center gap-1.5 rounded-md border border-card-border bg-card-surface px-2.5 py-1 font-mono text-xs text-primary tabular-nums transition-colors hover:border-amber-border hover:bg-amber-tint"
                    >
                      <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>{formatAudioTime(para.start)}</span>
                    </button>
                    <span className="font-mono text-xs text-on-surface-variant tabular-nums">
                      Đoạn {idx + 1}
                    </span>
                  </div>

                  <textarea
                    rows={3}
                    value={para.text}
                    aria-label={`Chỉnh sửa đoạn bản đọc ${idx + 1}`}
                    onChange={(e) =>
                      handleParagraphTextChange(idx, e.target.value)
                    }
                    className="w-full resize-y rounded-lg border border-card-border bg-card-surface px-3 py-2.5 text-sm leading-relaxed text-on-surface transition-colors focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
                  />
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {/* Tab 3: Thuật ngữ đã thay (Stitch Screen 4 Audit Table) */}
      {activeTab === "terms" && (
        <section
          role="tabpanel"
          aria-label="Danh sách thuật ngữ đã tự động thay thế"
          className="flex flex-col overflow-hidden rounded-xl border border-card-border bg-card-surface"
        >
          {/* Toolbar */}
          <div className="flex flex-col justify-between gap-3 border-b border-card-border p-4 sm:flex-row sm:items-center">
            <div className="relative max-w-md flex-1">
              <Search
                className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-on-surface-variant"
                aria-hidden="true"
              />
              <label htmlFor="term-filter-input" className="sr-only">
                Lọc thuật ngữ đã thay
              </label>
              <input
                id="term-filter-input"
                type="search"
                value={termFilter}
                onChange={(e) => setTermFilter(e.target.value)}
                placeholder="Lọc thuật ngữ đã thay..."
                className="w-full rounded-lg border border-card-border bg-surface py-2 pr-3 pl-9 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
              />
            </div>

            <p className="text-xs text-on-surface-variant">
              Kiểm tra nhanh và hoàn tác các thuật ngữ được hệ thống tự động
              chuẩn hóa trong bài giảng.
            </p>
          </div>

          {filteredReplacements.length === 0 ? (
            <p className="p-8 text-center text-sm text-on-surface-variant">
              {initialResult.replacements.length === 0
                ? "Không có thuật ngữ nào được thay thế trong phiên này."
                : "Không tìm thấy thuật ngữ phù hợp với từ khóa lọc."}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="border-b border-card-border bg-surface">
                    <th
                      scope="col"
                      className="px-4 py-3 text-xs font-medium text-on-surface-variant"
                    >
                      Cụm từ gốc nghe được
                    </th>
                    <th
                      scope="col"
                      className="px-4 py-3 text-xs font-medium text-on-surface-variant"
                    >
                      Thuật ngữ đã chuẩn hóa
                    </th>
                    <th
                      scope="col"
                      className="px-4 py-3 text-xs font-medium text-on-surface-variant"
                    >
                      Mốc thời gian / Điểm khớp
                    </th>
                    <th
                      scope="col"
                      className="px-4 py-3 text-right text-xs font-medium text-on-surface-variant"
                    >
                      Thao tác
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-card-border">
                  {filteredReplacements.map(({ rep, key }) => {
                    const seg = segmentById.get(rep.segment_id);
                    const jumpSeconds = seg?.start ?? 0;
                    const timestampLabel = formatAudioTime(jumpSeconds);
                    const scorePercent = Math.round(rep.score * 100);
                    const isReverted = Boolean(revertedKeys[key]);

                    return (
                      <tr
                        key={key}
                        className={`transition-colors hover:bg-surface-elevated ${
                          isReverted ? "bg-surface-elevated/70" : ""
                        }`}
                      >
                        <td className="px-4 py-3.5 text-sm text-on-surface-variant">
                          {rep.original}
                        </td>
                        <td className="px-4 py-3.5">
                          <span className="inline-flex items-center rounded-md border border-amber-border bg-amber-tint px-2.5 py-1 text-xs font-medium text-on-amber-tint">
                            {rep.replaced}
                          </span>
                        </td>
                        <td className="px-4 py-3.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => seekTo(jumpSeconds)}
                              aria-label={`Nhảy tới mốc ${timestampLabel}`}
                              className="inline-flex items-center gap-1 rounded-md px-2 py-1 font-mono text-xs text-primary tabular-nums transition-colors hover:bg-amber-tint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                            >
                              <Clock
                                className="h-3.5 w-3.5 shrink-0"
                                aria-hidden="true"
                              />
                              <span>{timestampLabel}</span>
                            </button>
                            <span className="rounded-md border border-card-border bg-surface-elevated px-2 py-0.5 font-mono text-xs text-on-surface-variant tabular-nums">
                              {scorePercent}%
                            </span>
                          </div>
                        </td>
                        <td className="px-4 py-3.5 text-right">
                          <button
                            type="button"
                            onClick={() =>
                              handleToggleRevertReplacement(rep, key)
                            }
                            className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium text-on-surface-variant transition-colors hover:bg-surface hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                          >
                            {isReverted ? (
                              <>
                                <RotateCcw
                                  className="h-3.5 w-3.5 shrink-0 text-primary"
                                  aria-hidden="true"
                                />
                                <span className="text-on-amber-tint">
                                  Khôi phục
                                </span>
                              </>
                            ) : (
                              <>
                                <Undo2
                                  className="h-3.5 w-3.5 shrink-0"
                                  aria-hidden="true"
                                />
                                <span>Hoàn tác</span>
                              </>
                            )}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* Tab 4: Tóm tắt & Mục lục */}
      {activeTab === "summary" && (
        <section
          role="tabpanel"
          aria-label="Tóm tắt và mục lục ôn tập"
          className="flex flex-col gap-5"
        >
          {/* Overall Summary */}
          <div className="rounded-xl border border-card-border bg-card-surface p-5 sm:p-6">
            <h2 className="mb-2 text-base font-semibold text-on-surface">
              Tóm tắt tổng quan
            </h2>
            <p className="text-sm leading-relaxed text-on-surface-variant">
              {initialResult.summary.overall ||
                "Chưa có tóm tắt tổng quan cho bài giảng này."}
            </p>
          </div>

          {/* Clickable Timeline TOC */}
          <div className="rounded-xl border border-card-border bg-card-surface p-5 sm:p-6">
            <h2 className="mb-3 text-base font-semibold text-on-surface">
              Mục lục theo mốc thời gian
            </h2>
            {initialResult.summary.sections.length === 0 ? (
              <p className="text-sm text-on-surface-variant">
                Chưa có mục lục chi tiết.
              </p>
            ) : (
              <ol className="flex flex-col gap-2.5">
                {initialResult.summary.sections.map((sec, idx) => (
                  <li key={`${sec.start}-${idx}`}>
                    <button
                      type="button"
                      onClick={() => seekTo(sec.start)}
                      className="flex w-full items-start gap-3 rounded-lg border border-card-border bg-surface p-3.5 text-left transition-colors hover:border-amber-border hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                    >
                      <span className="mt-0.5 shrink-0 rounded-md border border-amber-border bg-amber-tint px-2 py-0.5 font-mono text-xs font-medium text-on-amber-tint tabular-nums">
                        {formatAudioTime(sec.start)}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block text-sm font-semibold text-on-surface">
                          {sec.title}
                        </span>
                        {sec.note && (
                          <span className="mt-0.5 block text-xs font-medium text-on-amber-tint">
                            {sec.note}
                          </span>
                        )}
                        {sec.detail && (
                          <span className="mt-1 block text-xs leading-relaxed text-on-surface-variant">
                            {sec.detail}
                          </span>
                        )}
                      </span>
                    </button>
                  </li>
                ))}
              </ol>
            )}
          </div>

          {/* Keywords & Review Questions */}
          <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
            <div className="rounded-xl border border-card-border bg-card-surface p-5">
              <h2 className="mb-3 text-base font-semibold text-on-surface">
                Từ khóa chính
              </h2>
              {initialResult.summary.keywords.length === 0 ? (
                <p className="text-sm text-on-surface-variant">
                  Không có từ khóa được trích xuất.
                </p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {initialResult.summary.keywords.map((kw, idx) => (
                    <span
                      key={`${kw}-${idx}`}
                      className="inline-flex items-center rounded-md border border-amber-border bg-amber-tint px-2.5 py-1 text-xs font-medium text-on-amber-tint"
                    >
                      {kw}
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-xl border border-card-border bg-card-surface p-5">
              <h2 className="mb-3 text-base font-semibold text-on-surface">
                Câu hỏi ôn tập
              </h2>
              {initialResult.summary.questions.length === 0 ? (
                <p className="text-sm text-on-surface-variant">
                  Chưa có câu hỏi ôn tập.
                </p>
              ) : (
                <ol className="list-decimal space-y-2 pl-5 text-sm leading-relaxed text-on-surface">
                  {initialResult.summary.questions.map((q, idx) => (
                    <li key={`${idx}-${q}`}>{q}</li>
                  ))}
                </ol>
              )}
            </div>
          </div>

          {initialResult.summary.warnings.length > 0 && (
            <div className="rounded-xl border border-amber-border bg-amber-tint p-4 text-xs text-on-amber-tint">
              <ul className="list-disc space-y-1 pl-4">
                {initialResult.summary.warnings.map((w, idx) => (
                  <li key={idx}>{w}</li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}

      {/* Spatially separated End Session control */}
      <footer className="mt-4 border-t border-card-border pt-6">
        {endError && (
          <div className="mb-4">
            <ErrorAlert
              message_vi={endError.message_vi}
              hint_vi={endError.hint_vi}
            />
          </div>
        )}

        <button
          type="button"
          disabled={isEndingSession}
          onClick={() => {
            setConfirmingEnd(true);
            setEndError(null);
          }}
          className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-card-border bg-card-surface px-4 py-2 text-sm font-medium text-on-surface-variant transition-colors hover:border-error hover:bg-error-container hover:text-on-error-container disabled:cursor-not-allowed disabled:opacity-60"
        >
          <LogOut className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>Kết thúc phiên</span>
        </button>
      </footer>
    </div>
  );
}
