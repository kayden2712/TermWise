import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, Dispatch, RefObject } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowLeftRight,
  ArrowRight,
  BookOpen,
  ChevronDown,
  FileAudio,
  FileText,
  Loader2,
  RefreshCw,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { toApiClientError } from "../api/client";
import type { ApiClientError } from "../api/client";
import type {
  ApiClient,
  DomainItem,
  ReadMode,
  WizardState,
} from "../api/types";
import type { WizardAction } from "../hooks/useWizardState";
import { ErrorAlert } from "./ErrorAlert";

export interface StepTopicProps {
  api: Pick<
    ApiClient,
    "getDomains" | "uploadUserTerms" | "uploadContextDoc" | "deleteContextDoc"
  >;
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

  const [uploadingContextDoc, setUploadingContextDoc] = useState(false);
  const [removingContextDoc, setRemovingContextDoc] = useState(false);
  const [contextDocError, setContextDocError] = useState<{
    error: ApiClientError;
    op: "upload" | "delete";
  } | null>(null);
  const lastContextDocFileRef = useRef<File | null>(null);
  const contextDocInputRef = useRef<HTMLInputElement>(null);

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

  const handleSelectSavedDomain = (domainName: string) => {
    const current = state.topic.trim().toLowerCase();
    if (current === domainName.trim().toLowerCase()) {
      dispatch({ type: "SET_TOPIC", value: "" });
    } else {
      dispatch({ type: "SET_TOPIC", value: domainName });
    }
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

  const uploadContextDocFile = async (file: File) => {
    if (!api.uploadContextDoc) {
      return;
    }
    lastContextDocFileRef.current = file;
    setContextDocError(null);
    setUploadingContextDoc(true);
    try {
      const res = await api.uploadContextDoc(sessionId, file);
      if (!mountedRef.current) {
        return;
      }
      dispatch({
        type: "SET_CONTEXT_DOC_INFO",
        info: {
          filename: res.filename || file.name,
          char_count: res.char_count,
        },
      });
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setContextDocError({ error: toApiClientError(err), op: "upload" });
    } finally {
      if (mountedRef.current) {
        setUploadingContextDoc(false);
      }
    }
  };

  const handleContextDocInputChange = (
    event: ChangeEvent<HTMLInputElement>
  ) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) {
      void uploadContextDocFile(file);
    }
  };

  const handleRemoveContextDoc = async () => {
    if (!api.deleteContextDoc || removingContextDoc || uploadingContextDoc) {
      return;
    }
    setContextDocError(null);
    setRemovingContextDoc(true);
    try {
      await api.deleteContextDoc(sessionId);
      if (!mountedRef.current) {
        return;
      }
      lastContextDocFileRef.current = null;
      dispatch({ type: "SET_CONTEXT_DOC_INFO", info: null });
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setContextDocError({ error: toApiClientError(err), op: "delete" });
    } finally {
      if (mountedRef.current) {
        setRemovingContextDoc(false);
      }
    }
  };

  const activeUploadedFile = uploadedFile ?? state.uploadedFile;
  const trimmedTopic = state.topic.trim();

  const configuredOptionalCount =
    (state.readMode !== "smooth" ? 1 : 0) + (state.userTermsInfo ? 1 : 0);

  return (
    <section
      className="flex flex-col gap-6 font-sans"
      aria-labelledby="step-topic-title"
    >
      {/* Compact Uploaded File Confirmation Card */}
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

      {/* Single Optional Topic Input Card */}
      <div className="flex flex-col gap-4">
        <header className="flex flex-wrap items-baseline justify-between gap-2">
          <h1
            id="step-topic-title"
            ref={headingRef}
            tabIndex={-1}
            className="text-[18px] leading-[26px] font-semibold tracking-tight text-on-surface outline-none sm:text-[20px]"
          >
            Chủ đề &amp; Tùy chọn
          </h1>
          <span className="text-xs text-on-surface-variant">
            Giúp nhận diện chính xác từ chuyên ngành khi tách lời
          </span>
        </header>

        <div className="flex flex-col gap-4 rounded-xl border border-card-border bg-card-surface p-4 sm:p-5">
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label
                htmlFor="topic-input"
                className="flex items-center gap-2 text-[15px] font-semibold text-on-surface"
              >
                <BookOpen
                  className="h-4 w-4 text-primary"
                  aria-hidden="true"
                />
                <span>Đề tài bài giảng</span>
              </label>
              <span className="inline-flex items-center rounded-full border border-card-border bg-surface-elevated px-2.5 py-0.5 text-[11px] font-medium text-on-surface-variant">
                Không bắt buộc
              </span>
            </div>

            <div className="relative">
              <input
                id="topic-input"
                type="text"
                value={state.topic}
                onChange={(e) =>
                  dispatch({ type: "SET_TOPIC", value: e.target.value })
                }
                placeholder="Nhập tên đề tài (vd: cntt, Kinh tế lượng, Logistics)... hoặc để trống"
                className="min-h-[44px] w-full rounded-lg border border-card-border bg-surface py-2.5 pr-10 pl-3 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/25"
              />
              {trimmedTopic.length > 0 && (
                <button
                  type="button"
                  aria-label="Xóa đề tài"
                  onClick={() => dispatch({ type: "SET_TOPIC", value: "" })}
                  className="absolute top-1/2 right-2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-elevated hover:text-on-surface"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
            </div>

            <p className="text-xs leading-relaxed text-on-surface-variant">
              Có thể chọn gói lĩnh vực đã lưu, nhập chủ đề gợi ý hoặc để trống để
              hệ thống tự nhận diện từ âm thanh.
            </p>
          </div>

          {/* Saved Glossaries Quick-Select Chips */}
          <div className="flex flex-col gap-2 border-t border-card-border pt-3.5">
            <span className="text-xs font-medium text-on-surface-variant">
              Gói lĩnh vực đã lưu:
            </span>

            {domainsLoading ? (
              <div
                aria-label="Đang tải danh sách gói thuật ngữ"
                className="flex flex-wrap gap-2"
              >
                <div className="h-8 w-28 animate-pulse rounded-lg bg-surface-elevated" />
                <div className="h-8 w-36 animate-pulse rounded-lg bg-surface-elevated" />
              </div>
            ) : domainsError ? (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-border bg-amber-tint px-3 py-2 text-xs text-on-amber-tint"
              >
                <div className="flex items-center gap-1.5">
                  <AlertTriangle
                    className="h-3.5 w-3.5 shrink-0"
                    aria-hidden="true"
                  />
                  <span>
                    {domainsError.message_vi} Bạn vẫn có thể tự nhập đề tài hoặc
                    để trống.
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setDomainsReloadKey((k) => k + 1)}
                  className="inline-flex shrink-0 items-center gap-1 rounded-md border border-amber-border bg-surface px-2.5 py-1 text-xs font-medium text-on-amber-tint transition-colors hover:bg-surface-elevated"
                >
                  <RefreshCw className="h-3 w-3" aria-hidden="true" />
                  <span>Tải lại</span>
                </button>
              </div>
            ) : domains.length === 0 ? (
              <p className="text-xs text-on-surface-variant">
                Chưa có gói lĩnh vực nào được lưu. Bạn có thể nhập chủ đề gợi ý
                ở trên hoặc để trống để hệ thống tự nhận diện từ âm thanh.
              </p>
            ) : (
              <div className="flex flex-wrap gap-2">
                {domains.map((domain) => {
                  const isSelected =
                    trimmedTopic.toLowerCase() ===
                    domain.name.trim().toLowerCase();
                  return (
                    <button
                      key={domain.id}
                      type="button"
                      aria-pressed={isSelected}
                      onClick={() => handleSelectSavedDomain(domain.name)}
                      className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors duration-150 ${
                        isSelected
                          ? "border-amber-border bg-amber-tint text-on-amber-tint"
                          : "border-card-border bg-surface text-on-surface hover:border-outline hover:bg-surface-elevated"
                      }`}
                    >
                      <span>{domain.name}</span>
                      <span
                        className={`font-mono text-[11px] tabular-nums ${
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
          </div>
        </div>
      </div>

      {/* Optional Lecture Context Card */}
      <section
        aria-labelledby="lecture-context-heading"
        className="flex flex-col gap-4 rounded-xl border border-card-border bg-card-surface p-4 sm:p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2
            id="lecture-context-heading"
            className="text-[15px] font-semibold text-on-surface"
          >
            Ngữ cảnh bài giảng (không bắt buộc)
          </h2>
          <span className="text-xs text-on-surface-variant">
            Giúp nhận diện chính xác tên riêng, thuật ngữ và chủ đề
          </span>
        </div>

        <div className="flex flex-col gap-3.5">
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="context-title-input"
              className="text-[13px] font-semibold text-on-surface"
            >
              Tiêu đề bài giảng
            </label>
            <input
              id="context-title-input"
              type="text"
              value={state.title}
              disabled={isSubmitting}
              onChange={(e) =>
                dispatch({ type: "SET_TITLE", value: e.target.value })
              }
              placeholder="Ví dụ: Kiến trúc Transformer và Self-Attention"
              className="min-h-[42px] w-full rounded-lg border border-card-border bg-surface px-3 py-2 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/25 disabled:cursor-not-allowed disabled:opacity-50"
            />
          </div>

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="context-description-input"
              className="text-[13px] font-semibold text-on-surface"
            >
              Mô tả ngắn
            </label>
            <textarea
              id="context-description-input"
              rows={2}
              value={state.description}
              disabled={isSubmitting}
              onChange={(e) =>
                dispatch({ type: "SET_DESCRIPTION", value: e.target.value })
              }
              placeholder="Tóm tắt nội dung chính hoặc các khái niệm sẽ xuất hiện trong bài giảng..."
              className="w-full rounded-lg border border-card-border bg-surface px-3 py-2 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/25 disabled:cursor-not-allowed disabled:opacity-50"
            />
          </div>

          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="context-speaker-input"
                className="text-[13px] font-semibold text-on-surface"
              >
                Diễn giả
              </label>
              <input
                id="context-speaker-input"
                type="text"
                value={state.speaker}
                disabled={isSubmitting}
                onChange={(e) =>
                  dispatch({ type: "SET_SPEAKER", value: e.target.value })
                }
                placeholder="Tên giảng viên / diễn giả"
                className="min-h-[42px] w-full rounded-lg border border-card-border bg-surface px-3 py-2 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/25 disabled:cursor-not-allowed disabled:opacity-50"
              />
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="context-company-input"
                className="text-[13px] font-semibold text-on-surface"
              >
                Công ty
              </label>
              <input
                id="context-company-input"
                type="text"
                value={state.company}
                disabled={isSubmitting}
                onChange={(e) =>
                  dispatch({ type: "SET_COMPANY", value: e.target.value })
                }
                placeholder="Đơn vị / trường / doanh nghiệp"
                className="min-h-[42px] w-full rounded-lg border border-card-border bg-surface px-3 py-2 text-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/25 disabled:cursor-not-allowed disabled:opacity-50"
              />
            </div>
          </div>

          {/* Slide / Document upload */}
          <div className="flex flex-col gap-2.5 rounded-lg border border-card-border bg-surface p-3.5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex min-w-0 flex-col gap-1">
                <div className="flex flex-wrap items-center gap-2">
                  <label
                    htmlFor="context-doc-input"
                    className="text-[13px] font-semibold text-on-surface"
                  >
                    Slide / Tài liệu
                  </label>
                  {state.contextDocInfo && (
                    <span className="inline-flex shrink-0 items-center rounded-sm border border-amber-border bg-amber-tint px-2 py-0.5 font-mono text-xs font-medium text-on-amber-tint tabular-nums">
                      {state.contextDocInfo.char_count} ký tự
                    </span>
                  )}
                </div>
                <span className="text-xs text-on-surface-variant">
                  .pdf, .pptx, .docx, .txt, .md · Trích xuất thuật ngữ ngữ cảnh
                </span>
                {state.contextDocInfo && (
                  <span className="font-mono text-[11px] text-on-surface wrap-anywhere">
                    {state.contextDocInfo.filename}
                  </span>
                )}
              </div>

              <div className="flex shrink-0 items-center gap-2">
                <input
                  id="context-doc-input"
                  ref={contextDocInputRef}
                  type="file"
                  accept=".pdf,.pptx,.docx,.txt,.md"
                  disabled={
                    uploadingContextDoc || removingContextDoc || isSubmitting
                  }
                  onChange={handleContextDocInputChange}
                  className="sr-only"
                />
                <button
                  type="button"
                  disabled={
                    uploadingContextDoc || removingContextDoc || isSubmitting
                  }
                  onClick={() => contextDocInputRef.current?.click()}
                  className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-card-border bg-card-surface px-2.5 py-1.5 text-xs font-medium text-on-surface transition-colors duration-150 hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {uploadingContextDoc ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin"
                      aria-hidden="true"
                    />
                  ) : (
                    <FileText
                      className="h-3.5 w-3.5 text-on-surface-variant"
                      aria-hidden="true"
                    />
                  )}
                  <span>
                    {uploadingContextDoc
                      ? "Đang tải..."
                      : state.contextDocInfo
                        ? "Đổi tệp"
                        : "Tải tệp"}
                  </span>
                </button>

                {state.contextDocInfo && (
                  <button
                    type="button"
                    disabled={
                      uploadingContextDoc || removingContextDoc || isSubmitting
                    }
                    onClick={() => {
                      void handleRemoveContextDoc();
                    }}
                    className="inline-flex min-h-[36px] items-center gap-1 rounded-lg border border-card-border bg-card-surface px-2.5 py-1.5 text-xs font-medium text-on-surface-variant transition-colors duration-150 hover:border-error hover:bg-error-container hover:text-on-error-container disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {removingContextDoc ? (
                      <Loader2
                        className="h-3.5 w-3.5 animate-spin"
                        aria-hidden="true"
                      />
                    ) : (
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>{removingContextDoc ? "Đang gỡ..." : "Gỡ"}</span>
                  </button>
                )}
              </div>
            </div>

            {contextDocError && (
              <ErrorAlert
                message_vi={contextDocError.error.message_vi}
                hint_vi={contextDocError.error.hint_vi}
                onRetry={
                  contextDocError.op === "delete"
                    ? () => {
                        void handleRemoveContextDoc();
                      }
                    : lastContextDocFileRef.current
                      ? () => {
                          if (lastContextDocFileRef.current) {
                            void uploadContextDocFile(
                              lastContextDocFileRef.current
                            );
                          }
                        }
                      : undefined
                }
                retryLabel={
                  contextDocError.op === "delete" ? "Thử gỡ lại" : "Thử tải lại"
                }
              />
            )}
          </div>
        </div>
      </section>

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

              {/* User Terms (.csv / .txt) */}
              <div className="border-t border-card-border pt-4">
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
                        .csv, .txt ≤ 20 MB · Ưu tiên cao nhất trong phiên hiện
                        tại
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
                            className="h-3.5 w-3.5 animate-spin"
                            aria-hidden="true"
                          />
                        ) : (
                          <FileText
                            className="h-3.5 w-3.5 text-on-surface-variant"
                            aria-hidden="true"
                          />
                        )}
                        <span>
                          {uploadingTerms
                            ? "Đang tải..."
                            : state.userTermsInfo
                              ? "Đổi tệp"
                              : "Tải tệp"}
                        </span>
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
                      retryLabel="Thử tải lại"
                    />
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Submit Error */}
      {submitError && (
        <ErrorAlert
          message_vi={submitError.message_vi}
          hint_vi={submitError.hint_vi}
          autoFocus
        />
      )}

      {/* Footer Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
        <button
          type="button"
          onClick={onBack}
          disabled={isSubmitting}
          className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-card-border bg-card-surface px-4 py-2.5 text-sm font-medium text-on-surface transition-colors duration-150 hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-50"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          <span>Quay lại</span>
        </button>

        <button
          type="button"
          disabled={
            isSubmitting ||
            uploadingContextDoc ||
            removingContextDoc ||
            uploadingTerms
          }
          onClick={() => {
            void onSubmit();
          }}
          className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg bg-primary px-6 py-2.5 text-sm font-semibold text-on-primary transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isSubmitting ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              <span>Đang khởi tạo...</span>
            </>
          ) : (
            <>
              <span>Bắt đầu chuyển đổi</span>
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </>
          )}
        </button>
      </div>
    </section>
  );
}
