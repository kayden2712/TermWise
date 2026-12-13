import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent, Dispatch, MouseEvent, RefObject } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowLeftRight,
  ArrowRight,
  ChevronDown,
  FileAudio,
  FileText,
  Loader2,
  Paperclip,
  RefreshCw,
  SlidersHorizontal,
  Zap,
} from "lucide-react";
import { toApiClientError } from "../api/client";
import type { ApiClientError } from "../api/client";
import type {
  ApiClient,
  DomainItem,
  ReadMode,
  TopicMode,
  WizardState,
} from "../api/types";
import {
  canProceedFromTopic,
  computeNeedsPrepare,
} from "../hooks/useWizardState";
import type { WizardAction } from "../hooks/useWizardState";
import { ErrorAlert } from "./ErrorAlert";

export interface StepTopicProps {
  api: Pick<ApiClient, "getDomains" | "uploadUserTerms" | "uploadReferenceDoc">;
  sessionId: string;
  state: WizardState;
  dispatch: Dispatch<WizardAction>;
  onBack: () => void;
  onSubmit: () => void | Promise<void>;
  isSubmitting?: boolean;
  submitError?: ApiClientError | null;
  headingRef?: RefObject<HTMLHeadingElement | null>;
  uploadedFile?: WizardState["uploadedFile"];
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function formatDuration(seconds: number): string {
  const totalSeconds = Math.max(0, Math.round(seconds));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;
  const mm = String(minutes).padStart(2, "0");
  const ss = String(secs).padStart(2, "0");
  if (hours > 0) {
    return `${String(hours).padStart(2, "0")}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
}

function formatMegabytes(bytes: number): string {
  const mb = Math.max(0, bytes) / (1024 * 1024);
  if (bytes > 0 && mb < 0.1) {
    return mb.toFixed(2);
  }
  if (mb >= 100) {
    return mb.toFixed(0);
  }
  return mb.toFixed(1);
}

export function StepTopic({
  api,
  sessionId,
  state,
  dispatch,
  onBack,
  onSubmit,
  isSubmitting = false,
  submitError = null,
  headingRef,
  uploadedFile,
}: StepTopicProps) {
  const [domains, setDomains] = useState<DomainItem[]>([]);
  const [domainsLoading, setDomainsLoading] = useState(true);
  const [domainsError, setDomainsError] = useState<ApiClientError | null>(null);
  const [domainsReloadKey, setDomainsReloadKey] = useState(0);

  const [showAdvanced, setShowAdvanced] = useState(false);

  const [uploadingTerms, setUploadingTerms] = useState(false);
  const [termsError, setTermsError] = useState<ApiClientError | null>(null);
  const lastTermsFileRef = useRef<File | null>(null);
  const termsInputRef = useRef<HTMLInputElement>(null);

  const [uploadingDoc, setUploadingDoc] = useState(false);
  const [docError, setDocError] = useState<ApiClientError | null>(null);
  const lastDocFileRef = useRef<File | null>(null);
  const docInputRef = useRef<HTMLInputElement>(null);

  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setDomainsLoading(true);
    setDomainsError(null);

    api
      .getDomains(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted && mountedRef.current) {
          setDomains(res.domains);
          setDomainsLoading(false);
        }
      })
      .catch((err) => {
        if (
          controller.signal.aborted ||
          isAbortError(err) ||
          !mountedRef.current
        ) {
          return;
        }
        setDomainsError(toApiClientError(err));
        setDomainsLoading(false);
      });

    return () => {
      controller.abort();
    };
  }, [api, domainsReloadKey]);

  const selectTopicMode = useCallback(
    (mode: Exclude<TopicMode, null>) => {
      if (state.topicMode !== mode) {
        dispatch({ type: "SET_TOPIC_MODE", mode });
      }
    },
    [dispatch, state.topicMode]
  );

  const handleCardSurfaceClick = (
    event: MouseEvent<HTMLDivElement>,
    mode: Exclude<TopicMode, null>
  ) => {
    if ((event.target as HTMLElement).closest("button, input, label, select")) {
      return;
    }
    selectTopicMode(mode);
  };

  const handleSelectDomain = (domainId: string) => {
    if (state.topicMode !== "existing") {
      dispatch({ type: "SET_TOPIC_MODE", mode: "existing" });
    }
    dispatch({ type: "SET_SELECTED_DOMAIN", domain: domainId });
  };

  const uploadTermsFile = async (file: File) => {
    lastTermsFileRef.current = file;
    setTermsError(null);
    setUploadingTerms(true);
    try {
      const res = await api.uploadUserTerms(sessionId, file);
      if (!mountedRef.current) {
        return;
      }
      dispatch({
        type: "SET_USER_TERMS_INFO",
        info: { filename: file.name, count: res.count },
      });
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setTermsError(toApiClientError(err));
    } finally {
      if (mountedRef.current) {
        setUploadingTerms(false);
      }
    }
  };

  const handleTermsInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) {
      void uploadTermsFile(file);
    }
  };

  const uploadRefDocFile = async (file: File) => {
    lastDocFileRef.current = file;
    setDocError(null);
    setUploadingDoc(true);
    try {
      const res = await api.uploadReferenceDoc(sessionId, file);
      if (!mountedRef.current) {
        return;
      }
      dispatch({
        type: "SET_REFERENCE_DOC_INFO",
        info: { filename: file.name, chars: res.chars },
      });
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setDocError(toApiClientError(err));
    } finally {
      if (mountedRef.current) {
        setUploadingDoc(false);
      }
    }
  };

  const handleDocInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) {
      void uploadRefDocFile(file);
    }
  };

  const activeUploadedFile = uploadedFile ?? state.uploadedFile;
  const trimmedNewTopic = state.newTopic.trim();
  const hasNewTopic = trimmedNewTopic.length > 0;
  const needsPrepare = computeNeedsPrepare(state);
  const canProceed = canProceedFromTopic(state);
  const primaryCtaLabel = needsPrepare
    ? "Chuẩn bị thuật ngữ"
    : "Bắt đầu chuyển đổi";

  const configuredOptionalCount =
    (state.readMode !== "smooth" ? 1 : 0) +
    (state.userTermsInfo ? 1 : 0) +
    (state.referenceDocInfo ? 1 : 0);

  const refDocDisabled = !state.useTranscript || uploadingDoc;

  return (
    <section
      className="flex flex-col gap-6 font-sans"
      aria-labelledby="step-topic-title"
    >
      {/* Compact Uploaded File Confirmation Card (Stitch Screen 2) */}
      {activeUploadedFile && (
        <div
          aria-label="Tệp bài giảng đã tải lên"
          className="flex flex-col gap-2.5 rounded-xl border border-card-border bg-card-surface p-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-2.5">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-amber-border bg-amber-tint text-on-amber-tint">
                <FileAudio className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="text-sm font-semibold text-on-surface wrap-anywhere">
                  {activeUploadedFile.filename}
                </span>
                <span className="inline-flex shrink-0 items-center rounded-sm border border-card-border bg-surface-elevated px-2 py-0.5 font-mono text-xs text-on-surface-variant tabular-nums">
                  {formatDuration(activeUploadedFile.duration)}
                </span>
              </div>
            </div>

            <button
              type="button"
              onClick={onBack}
              disabled={isSubmitting}
              className="inline-flex min-h-[36px] shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[13px] font-medium text-on-surface-variant transition-colors duration-150 hover:bg-surface-elevated hover:text-on-surface disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ArrowLeftRight className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Đổi tệp</span>
            </button>
          </div>

          <div className="flex items-center gap-3">
            <div
              className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-elevated"
              aria-hidden="true"
            >
              <div className="h-full w-full rounded-full bg-primary" />
            </div>
            <span className="shrink-0 font-mono text-xs text-on-surface-variant tabular-nums">
              {formatMegabytes(activeUploadedFile.sizeBytes)} /{" "}
              {formatMegabytes(activeUploadedFile.sizeBytes)} MB
            </span>
          </div>
        </div>
      )}

      {/* Topic Selection Header */}
      <div className="flex flex-col gap-4">
        <header className="flex flex-wrap items-baseline justify-between gap-2">
          <h1
            id="step-topic-title"
            ref={headingRef}
            tabIndex={-1}
            className="text-[18px] leading-[26px] font-semibold tracking-tight text-on-surface outline-none sm:text-[20px]"
          >
            Chọn chủ đề &amp; thuật ngữ
          </h1>
          <span className="text-xs text-on-surface-variant">
            Giúp nhận diện chính xác từ chuyên ngành khi tách lời
          </span>
        </header>

        {/* 3-Column Equal-Height Interactive Radio Cards */}
        <fieldset
          role="radiogroup"
          aria-labelledby="step-topic-title"
          className="grid grid-cols-1 gap-4 md:grid-cols-3 md:items-stretch"
        >
          <legend className="sr-only">
            Chọn phương thức chuẩn bị chủ đề và thuật ngữ
          </legend>

          {/* Card 1: Existing Domain */}
          <div
            onClick={(e) => handleCardSurfaceClick(e, "existing")}
            className={`flex h-full cursor-pointer flex-col justify-between gap-4 rounded-xl bg-card-surface p-4 transition-colors duration-150 ${
              state.topicMode === "existing"
                ? "border-2 border-primary"
                : "border border-card-border hover:border-outline"
            }`}
          >
            <div className="flex flex-col gap-3">
              <label
                htmlFor="topic-mode-existing"
                className="flex cursor-pointer items-center justify-between gap-2"
              >
                <input
                  id="topic-mode-existing"
                  type="radio"
                  name="topic-mode"
                  value="existing"
                  checked={state.topicMode === "existing"}
                  onChange={() => selectTopicMode("existing")}
                  className="peer sr-only"
                />
                <span className="text-[15px] font-semibold text-on-surface">
                  <span className="sr-only">Chọn </span>Lĩnh vực có sẵn
                </span>
                <span
                  aria-hidden="true"
                  className={`h-4 w-4 shrink-0 rounded-full bg-card-surface transition-colors peer-focus-visible:ring-2 peer-focus-visible:ring-primary peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-card-surface ${
                    state.topicMode === "existing"
                      ? "border-4 border-primary"
                      : "border border-outline"
                  }`}
                />
              </label>

              {/* Domain Options */}
              {domainsLoading ? (
                <div
                  aria-label="Đang tải danh sách lĩnh vực"
                  className="flex flex-col gap-1.5"
                >
                  <div className="h-9 w-full animate-pulse rounded-lg bg-surface-elevated" />
                  <div className="h-9 w-full animate-pulse rounded-lg bg-surface-elevated" />
                </div>
              ) : domainsError ? (
                <div
                  role="status"
                  className="flex flex-col gap-2 rounded-lg border border-amber-border bg-amber-tint p-2.5 text-xs text-on-amber-tint"
                >
                  <div className="flex items-start gap-1.5">
                    <AlertTriangle
                      className="mt-0.5 h-3.5 w-3.5 shrink-0"
                      aria-hidden="true"
                    />
                    <span>
                      {domainsError.message_vi} Bạn vẫn có thể chọn đề tài mới
                      hoặc bỏ qua chủ đề.
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setDomainsReloadKey((k) => k + 1)}
                    className="inline-flex w-fit items-center gap-1 rounded-md border border-amber-border bg-surface px-2.5 py-1 text-xs font-medium text-on-amber-tint transition-colors hover:bg-surface-elevated"
                  >
                    <RefreshCw className="h-3 w-3" aria-hidden="true" />
                    <span>Tải lại</span>
                  </button>
                </div>
              ) : domains.length === 0 ? (
                <p className="text-xs text-on-surface-variant">
                  Chưa có lĩnh vực có sẵn nào trong hệ thống.
                </p>
              ) : (
                <div className="flex max-h-44 flex-col gap-1.5 overflow-y-auto pr-0.5">
                  {domains.map((domain) => {
                    const isSelected =
                      state.topicMode === "existing" &&
                      state.selectedDomain === domain.id;
                    return (
                      <button
                        key={domain.id}
                        type="button"
                        aria-pressed={isSelected}
                        onClick={() => handleSelectDomain(domain.id)}
                        className={`flex min-h-[38px] w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs font-medium transition-colors duration-150 ${
                          isSelected
                            ? "border-amber-border bg-amber-tint text-on-amber-tint"
                            : "border-card-border bg-surface text-on-surface hover:border-outline"
                        }`}
                      >
                        <span className="truncate">{domain.name}</span>
                        <span
                          className={`shrink-0 font-mono text-[11px] tabular-nums ${
                            isSelected
                              ? "text-on-amber-tint/90"
                              : "text-on-surface-variant"
                          }`}
                        >
                          · {domain.term_count} thuật ngữ
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              {state.topicMode === "existing" && (
                <label className="flex cursor-pointer items-start gap-2 pt-1 text-xs leading-snug text-on-surface">
                  <input
                    type="checkbox"
                    checked={state.useTranscript}
                    onChange={(e) =>
                      dispatch({
                        type: "SET_USE_TRANSCRIPT",
                        value: e.target.checked,
                      })
                    }
                    className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded accent-primary"
                  />
                  <span>Phát hiện thêm thuật ngữ từ chính bản ghi</span>
                </label>
              )}
            </div>

            <p className="text-xs leading-relaxed text-on-surface-variant text-pretty">
              Tự động chuẩn hóa theo bộ thuật ngữ chuẩn
            </p>
          </div>

          {/* Card 2: New Topic */}
          <div
            onClick={(e) => handleCardSurfaceClick(e, "new_topic")}
            className={`flex h-full cursor-pointer flex-col justify-between gap-4 rounded-xl bg-card-surface p-4 transition-colors duration-150 ${
              state.topicMode === "new_topic"
                ? "border-2 border-primary"
                : "border border-card-border hover:border-outline"
            }`}
          >
            <div className="flex flex-col gap-3">
              <label
                htmlFor="topic-mode-new"
                className="flex cursor-pointer items-center justify-between gap-2"
              >
                <input
                  id="topic-mode-new"
                  type="radio"
                  name="topic-mode"
                  value="new_topic"
                  checked={state.topicMode === "new_topic"}
                  onChange={() => selectTopicMode("new_topic")}
                  className="peer sr-only"
                />
                <span className="text-[15px] font-semibold text-on-surface">
                  <span className="sr-only">Nhập </span>Đề tài mới
                </span>
                <span
                  aria-hidden="true"
                  className={`h-4 w-4 shrink-0 rounded-full bg-card-surface transition-colors peer-focus-visible:ring-2 peer-focus-visible:ring-primary peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-card-surface ${
                    state.topicMode === "new_topic"
                      ? "border-4 border-primary"
                      : "border border-outline"
                  }`}
                />
              </label>

              <div>
                <label htmlFor="new-topic-input" className="sr-only">
                  Tên đề tài
                </label>
                <input
                  id="new-topic-input"
                  type="text"
                  value={state.newTopic}
                  onFocus={() => selectTopicMode("new_topic")}
                  onChange={(e) => {
                    if (state.topicMode !== "new_topic") {
                      dispatch({ type: "SET_TOPIC_MODE", mode: "new_topic" });
                    }
                    dispatch({ type: "SET_NEW_TOPIC", value: e.target.value });
                  }}
                  placeholder="Nhập tên đề tài (vd: Kinh tế lượng)..."
                  className="min-h-[38px] w-full rounded-lg border border-card-border bg-surface px-2.5 py-2 text-xs text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
                />
              </div>

              {state.topicMode === "new_topic" && (
                <div className="flex flex-col gap-2 pt-0.5">
                  <label className="flex cursor-pointer items-start gap-2 text-xs leading-snug text-on-surface">
                    <input
                      type="checkbox"
                      checked={state.useTranscript}
                      onChange={(e) =>
                        dispatch({
                          type: "SET_USE_TRANSCRIPT",
                          value: e.target.checked,
                        })
                      }
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded accent-primary"
                    />
                    <span>Phát hiện thuật ngữ từ chính bản ghi</span>
                  </label>

                  <div className="space-y-1">
                    <label
                      className={`flex items-start gap-2 text-xs leading-snug ${
                        hasNewTopic
                          ? "cursor-pointer text-on-surface"
                          : "cursor-not-allowed text-on-surface-variant"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={state.useWiki && hasNewTopic}
                        disabled={!hasNewTopic}
                        onChange={(e) =>
                          dispatch({
                            type: "SET_USE_WIKI",
                            value: e.target.checked,
                          })
                        }
                        className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded accent-primary disabled:opacity-45"
                      />
                      <span>
                        Tra cứu thêm thuật ngữ trên Wikipedia theo đề tài
                      </span>
                    </label>
                    {!hasNewTopic && (
                      <p className="pl-5.5 text-[11px] leading-snug text-on-surface-variant">
                        Nhập tên đề tài ở trên để bật tra cứu Wikipedia.
                      </p>
                    )}
                  </div>
                </div>
              )}
            </div>

            <p className="text-xs leading-relaxed text-on-surface-variant text-pretty">
              Tự động tra Wikipedia &amp; áp dụng từ khóa chuyên ngành
            </p>
          </div>

          {/* Card 3: Skip Topic */}
          <div
            onClick={(e) => handleCardSurfaceClick(e, "skip")}
            className={`flex h-full cursor-pointer flex-col justify-between gap-4 rounded-xl bg-card-surface p-4 transition-colors duration-150 ${
              state.topicMode === "skip"
                ? "border-2 border-primary"
                : "border border-card-border hover:border-outline"
            }`}
          >
            <div className="flex flex-col gap-3">
              <label
                htmlFor="topic-mode-skip"
                className="flex cursor-pointer items-center justify-between gap-2"
              >
                <input
                  id="topic-mode-skip"
                  type="radio"
                  name="topic-mode"
                  value="skip"
                  checked={state.topicMode === "skip"}
                  onChange={() => selectTopicMode("skip")}
                  className="peer sr-only"
                />
                <span className="text-[15px] font-semibold text-on-surface">
                  Bỏ qua chủ đề
                </span>
                <span
                  aria-hidden="true"
                  className={`h-4 w-4 shrink-0 rounded-full bg-card-surface transition-colors peer-focus-visible:ring-2 peer-focus-visible:ring-primary peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-card-surface ${
                    state.topicMode === "skip"
                      ? "border-4 border-primary"
                      : "border border-outline"
                  }`}
                />
              </label>

              <p className="text-xs leading-relaxed text-on-surface-variant text-pretty">
                Chuyển đổi trực tiếp không dùng từ điển thuật ngữ
              </p>
            </div>

            <div className="flex items-center gap-1.5 text-on-surface-variant">
              <Zap
                className="h-3.5 w-3.5 shrink-0 text-secondary-blue"
                aria-hidden="true"
              />
              <span className="text-xs font-medium">
                Phù hợp bản ghi phổ thông
              </span>
            </div>
          </div>
        </fieldset>
      </div>

      {/* Preferences & Collapsible Accordion */}
      <div className="flex flex-col gap-4">
        {/* Prominent Toggle Switch Row */}
        <label className="flex cursor-pointer items-center justify-between gap-4 rounded-xl border border-card-border bg-card-surface p-4 transition-colors duration-150 hover:border-outline">
          <div className="flex min-w-0 flex-col gap-0.5">
            <span className="text-[15px] font-semibold text-on-surface">
              Giữ nguyên thuật ngữ gốc (không dịch sang tiếng Việt)
            </span>
            <span
              id="keep-original-desc"
              className="text-xs leading-relaxed text-on-surface-variant"
            >
              Bảo toàn nguyên dạng thuật ngữ chuyên ngành (Gradient Descent,
              Backpropagation) thay vì phiên âm.
            </span>
          </div>

          <span className="relative inline-flex shrink-0 items-center">
            <input
              type="checkbox"
              checked={state.keepOriginal}
              aria-describedby="keep-original-desc"
              onChange={(e) =>
                dispatch({
                  type: "SET_KEEP_ORIGINAL",
                  value: e.target.checked,
                })
              }
              className="peer sr-only"
            />
            <span
              aria-hidden="true"
              className="relative inline-flex h-6 w-11 items-center rounded-full border-2 border-transparent bg-surface-elevated transition-colors duration-150 peer-checked:bg-primary peer-focus-visible:ring-2 peer-focus-visible:ring-primary peer-focus-visible:ring-offset-2 peer-focus-visible:ring-offset-card-surface"
            >
              <span
                className={`inline-block h-5 w-5 rounded-full transition-transform duration-150 ${
                  state.keepOriginal
                    ? "translate-x-5 bg-on-primary"
                    : "translate-x-0 bg-on-surface-variant"
                }`}
              />
            </span>
          </span>
        </label>

        {/* Collapsible Accordion: Tùy chọn thêm */}
        <div className="overflow-hidden rounded-xl border border-card-border bg-card-surface">
          <button
            type="button"
            aria-expanded={showAdvanced}
            aria-controls="step-topic-advanced-panel"
            onClick={() => setShowAdvanced((prev) => !prev)}
            className="flex min-h-[48px] w-full items-center justify-between gap-3 px-4 py-3.5 text-left transition-colors duration-150 hover:bg-surface-elevated"
          >
            <span className="flex items-center gap-2.5">
              <SlidersHorizontal
                className="h-4 w-4 text-on-surface-variant"
                aria-hidden="true"
              />
              <span className="text-[15px] font-semibold text-on-surface">
                Tùy chọn thêm
              </span>
              {configuredOptionalCount > 0 && (
                <span className="inline-flex items-center rounded-full border border-amber-border bg-amber-tint px-2 py-0.5 font-mono text-xs font-medium text-on-amber-tint tabular-nums">
                  {configuredOptionalCount} mục
                </span>
              )}
            </span>
            <ChevronDown
              className={`h-4 w-4 text-on-surface-variant transition-transform duration-200 ${
                showAdvanced ? "rotate-180" : ""
              }`}
              aria-hidden="true"
            />
          </button>

          {showAdvanced && (
            <div
              id="step-topic-advanced-panel"
              className="flex flex-col gap-5 border-t border-card-border p-4 sm:p-5"
            >
              {/* Reading Mode Segmented Control */}
              <fieldset className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
                <div className="flex flex-col gap-0.5">
                  <legend className="text-[13px] font-semibold text-on-surface">
                    Chế độ đọc bản ghi
                  </legend>
                  <span className="text-xs text-on-surface-variant">
                    Chọn cách trình bày câu chữ sau khi tách lời.
                  </span>
                </div>

                <div className="inline-flex self-start rounded-lg border border-card-border bg-surface p-1 sm:self-auto">
                  {(
                    [
                      { value: "smooth" as ReadMode, title: "Bản đọc mượt mà" },
                      { value: "verbatim" as ReadMode, title: "Nguyên văn" },
                    ] as const
                  ).map((opt) => {
                    const selected = state.readMode === opt.value;
                    return (
                      <label
                        key={opt.value}
                        className={`relative inline-flex min-h-[34px] cursor-pointer items-center rounded-md px-3 py-1.5 text-xs font-medium transition-colors duration-150 ${
                          selected
                            ? "border border-card-border bg-surface-elevated text-on-surface"
                            : "border border-transparent text-on-surface-variant hover:text-on-surface"
                        }`}
                      >
                        <input
                          type="radio"
                          name="read-mode"
                          value={opt.value}
                          checked={selected}
                          onChange={() =>
                            dispatch({
                              type: "SET_READ_MODE",
                              value: opt.value,
                            })
                          }
                          className="sr-only"
                        />
                        <span>{opt.title}</span>
                      </label>
                    );
                  })}
                </div>
              </fieldset>

              {/* 2-Column Upload Slots Grid */}
              <div className="grid grid-cols-1 gap-4 border-t border-card-border pt-4 md:grid-cols-2">
                {/* Slot 1: User Terms (.csv / .txt — Always enabled) */}
                <div className="flex flex-col gap-2.5 rounded-lg border border-card-border bg-surface p-3.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 flex-col gap-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <label
                          htmlFor="user-terms-input"
                          className="text-[13px] font-semibold text-on-surface"
                        >
                          <span className="sr-only">Danh sách </span>Thuật ngữ
                          riêng
                        </label>
                        {state.userTermsInfo && (
                          <span className="inline-flex shrink-0 items-center rounded-sm border border-amber-border bg-amber-tint px-2 py-0.5 text-xs font-medium text-on-amber-tint tabular-nums">
                            Đã nạp {state.userTermsInfo.count} thuật ngữ
                          </span>
                        )}
                      </div>
                      <span className="text-xs text-on-surface-variant">
                        .csv, .txt ≤ 20 MB · Dùng được ở mọi chế độ chủ đề
                      </span>
                      {state.userTermsInfo && (
                        <span className="font-mono text-[11px] text-on-surface-variant wrap-anywhere">
                          {state.userTermsInfo.filename}
                        </span>
                      )}
                    </div>

                    <div className="shrink-0">
                      <input
                        id="user-terms-input"
                        ref={termsInputRef}
                        type="file"
                        accept=".csv,.txt"
                        disabled={uploadingTerms}
                        onChange={handleTermsInputChange}
                        className="sr-only"
                      />
                      <button
                        type="button"
                        disabled={uploadingTerms}
                        onClick={() => termsInputRef.current?.click()}
                        className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-card-border bg-card-surface px-2.5 py-1.5 text-xs font-medium text-on-surface transition-colors duration-150 hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {uploadingTerms ? (
                          <Loader2
                            className="h-3.5 w-3.5 motion-safe:animate-spin text-primary"
                            aria-hidden="true"
                          />
                        ) : (
                          <Paperclip
                            className="h-3.5 w-3.5 text-primary"
                            aria-hidden="true"
                          />
                        )}
                        <span>{uploadingTerms ? "Đang tải…" : "Tải lên"}</span>
                      </button>
                    </div>
                  </div>

                  {termsError && (
                    <ErrorAlert
                      message_vi={termsError.message_vi}
                      hint_vi={termsError.hint_vi}
                      onRetry={
                        lastTermsFileRef.current
                          ? () => {
                              if (lastTermsFileRef.current) {
                                void uploadTermsFile(lastTermsFileRef.current);
                              }
                            }
                          : undefined
                      }
                    />
                  )}
                </div>

                {/* Slot 2: Reference Document (.txt / .md / .pdf, gated by useTranscript) */}
                <div className="flex flex-col gap-2.5 rounded-lg border border-card-border bg-surface p-3.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 flex-col gap-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <label
                          htmlFor="reference-doc-input"
                          className={`text-[13px] font-semibold ${
                            state.useTranscript
                              ? "text-on-surface"
                              : "text-on-surface-variant"
                          }`}
                        >
                          Tài liệu tham khảo
                        </label>
                        {state.referenceDocInfo && (
                          <span className="inline-flex shrink-0 items-center rounded-sm border border-secondary-blue-border bg-secondary-blue-soft px-2 py-0.5 text-xs font-medium text-secondary-blue tabular-nums">
                            Đã trích {state.referenceDocInfo.chars} ký tự
                          </span>
                        )}
                      </div>
                      <span className="text-xs text-on-surface-variant">
                        {state.useTranscript
                          ? ".txt, .md, .pdf ≤ 20 MB · Tự động trích thuật ngữ khi chuyển đổi"
                          : "Chỉ dùng khi bật 'Phát hiện thuật ngữ từ chính bản ghi'"}
                      </span>
                      {state.referenceDocInfo && (
                        <span className="font-mono text-[11px] text-on-surface-variant wrap-anywhere">
                          {state.referenceDocInfo.filename}
                        </span>
                      )}
                    </div>

                    <div className="shrink-0">
                      <input
                        id="reference-doc-input"
                        ref={docInputRef}
                        type="file"
                        accept=".txt,.md,.pdf"
                        disabled={refDocDisabled}
                        onChange={handleDocInputChange}
                        className="sr-only"
                      />
                      <button
                        type="button"
                        disabled={refDocDisabled}
                        onClick={() => docInputRef.current?.click()}
                        className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-card-border bg-card-surface px-2.5 py-1.5 text-xs font-medium text-on-surface transition-colors duration-150 hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-45"
                      >
                        {uploadingDoc ? (
                          <Loader2
                            className="h-3.5 w-3.5 motion-safe:animate-spin text-primary"
                            aria-hidden="true"
                          />
                        ) : (
                          <FileText
                            className="h-3.5 w-3.5 text-primary"
                            aria-hidden="true"
                          />
                        )}
                        <span>{uploadingDoc ? "Đang trích…" : "Tải lên"}</span>
                      </button>
                    </div>
                  </div>

                  {docError && (
                    <ErrorAlert
                      message_vi={docError.message_vi}
                      hint_vi={docError.hint_vi}
                      onRetry={
                        lastDocFileRef.current
                          ? () => {
                              if (lastDocFileRef.current) {
                                void uploadRefDocFile(lastDocFileRef.current);
                              }
                            }
                          : undefined
                      }
                    />
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {submitError && (
        <ErrorAlert
          message_vi={submitError.message_vi}
          hint_vi={submitError.hint_vi}
          autoFocus
          onRetry={() => {
            void onSubmit();
          }}
        />
      )}

      {/* Bottom Action Bar */}
      <footer className="space-y-2 border-t border-card-border pt-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            onClick={onBack}
            disabled={isSubmitting}
            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg border border-card-border bg-card-surface px-5 py-2.5 text-sm font-medium text-on-surface transition-colors duration-150 hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-45"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            <span>Quay lại</span>
          </button>

          <button
            type="button"
            onClick={() => {
              void onSubmit();
            }}
            disabled={!canProceed || isSubmitting}
            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg bg-primary px-6 py-2.5 text-sm font-semibold text-on-primary transition-colors duration-150 hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-45"
          >
            {isSubmitting ? (
              <Loader2
                className="h-4 w-4 motion-safe:animate-spin"
                aria-hidden="true"
              />
            ) : null}
            <span>{primaryCtaLabel}</span>
            {!isSubmitting ? (
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            ) : null}
          </button>
        </div>

        {!canProceed && !isSubmitting && (
          <p className="text-right text-xs text-on-surface-variant">
            Hãy chọn một lĩnh vực có sẵn, nhập đề tài mới hoặc chọn Bỏ qua để
            tiếp tục.
          </p>
        )}
      </footer>
    </section>
  );
}
