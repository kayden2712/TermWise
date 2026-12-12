import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent, Dispatch, RefObject } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  FastForward,
  FileSpreadsheet,
  FileText,
  Loader2,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  Upload,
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
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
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
        if (controller.signal.aborted || isAbortError(err) || !mountedRef.current) {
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
    <section className="space-y-6 font-sans" aria-labelledby="step-topic-title">
      <header className="space-y-1.5">
        <h1
          id="step-topic-title"
          ref={headingRef}
          tabIndex={-1}
          className="font-serif text-2xl font-semibold tracking-tight text-[var(--color-ink)] outline-none sm:text-3xl"
        >
          Chọn chủ đề & thuật ngữ
        </h1>
        <p className="text-sm text-[var(--color-ink-muted)] sm:text-base">
          Chọn cách cung cấp từ điển thuật ngữ để hệ thống hiệu đính chính xác
          các khái niệm chuyên ngành.
        </p>
      </header>

      <fieldset className="space-y-3.5" role="radiogroup">
        <legend className="sr-only">
          Chọn phương thức chuẩn bị chủ đề và thuật ngữ
        </legend>

        {/* Card 1: Existing Domain */}
        <div
          className={`rounded-2xl border p-4 transition-colors sm:p-5 ${
            state.topicMode === "existing"
              ? "border-[var(--color-primary)] bg-[var(--color-primary-soft)]/50 ring-1 ring-[var(--color-primary)]"
              : "border-[var(--color-border)] bg-[var(--color-surface)] hover:border-stone-300"
          }`}
        >
          <label
            htmlFor="topic-mode-existing"
            className="flex min-h-[44px] cursor-pointer items-start gap-3"
          >
            <input
              id="topic-mode-existing"
              type="radio"
              name="topic-mode"
              value="existing"
              checked={state.topicMode === "existing"}
              onChange={() => selectTopicMode("existing")}
              className="mt-1 h-4 w-4 shrink-0 accent-[var(--color-primary)]"
            />
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[var(--color-primary-soft)] text-[var(--color-primary)]">
              <BookOpen className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0 flex-1">
              <span className="block text-base font-semibold text-[var(--color-ink)]">
                Chọn lĩnh vực có sẵn
              </span>
              <span className="block text-sm text-[var(--color-ink-muted)]">
                Sử dụng bộ thuật ngữ chuyên ngành đã được kiểm chứng sẵn trong
                hệ thống.
              </span>
            </div>
          </label>

          <div className="mt-3.5 space-y-3 pl-7 sm:pl-10">
            {domainsLoading ? (
              <div
                aria-label="Đang tải danh sách lĩnh vực"
                className="flex flex-wrap gap-2"
              >
                <div className="h-11 w-36 animate-pulse rounded-xl bg-[var(--color-surface-muted)]" />
                <div className="h-11 w-40 animate-pulse rounded-xl bg-[var(--color-surface-muted)]" />
                <div className="h-11 w-32 animate-pulse rounded-xl bg-[var(--color-surface-muted)]" />
              </div>
            ) : domainsError ? (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-[var(--color-warning-soft)] px-3.5 py-2.5 text-sm text-[var(--color-warning)]"
              >
                <div className="flex items-start gap-2">
                  <AlertTriangle
                    className="mt-0.5 h-4 w-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span>
                    {domainsError.message_vi} Bạn vẫn có thể chọn nhập đề tài
                    mới hoặc bỏ qua chủ đề.
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setDomainsReloadKey((k) => k + 1)}
                  className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-amber-300 bg-[var(--color-surface)] px-3 py-1 text-xs font-semibold text-[var(--color-warning)] hover:bg-amber-50"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Tải lại</span>
                </button>
              </div>
            ) : domains.length === 0 ? (
              <p className="text-sm text-[var(--color-ink-muted)]">
                Chưa có lĩnh vực có sẵn nào trong hệ thống.
              </p>
            ) : (
              <div className="flex flex-wrap gap-2">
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
                      className={`inline-flex min-h-[44px] items-center gap-2 rounded-xl border px-3.5 py-2 text-sm font-medium transition-colors ${
                        isSelected
                          ? "border-[var(--color-primary)] bg-[var(--color-primary)] text-white shadow-xs"
                          : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-ink)] hover:border-indigo-300 hover:bg-[var(--color-primary-soft)]/60"
                      }`}
                    >
                      <span>{domain.name}</span>
                      <span
                        className={`text-xs tabular-nums ${
                          isSelected
                            ? "text-indigo-100"
                            : "text-[var(--color-ink-muted)]"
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
              <label className="flex min-h-[44px] cursor-pointer items-center gap-2.5 pt-1 text-sm text-[var(--color-ink)]">
                <input
                  type="checkbox"
                  checked={state.useTranscript}
                  onChange={(e) =>
                    dispatch({
                      type: "SET_USE_TRANSCRIPT",
                      value: e.target.checked,
                    })
                  }
                  className="h-4 w-4 rounded accent-[var(--color-primary)]"
                />
                <span>Phát hiện thêm thuật ngữ từ chính bản ghi</span>
              </label>
            )}
          </div>
        </div>

        {/* Card 2: New Topic */}
        <div
          className={`rounded-2xl border p-4 transition-colors sm:p-5 ${
            state.topicMode === "new_topic"
              ? "border-[var(--color-primary)] bg-[var(--color-primary-soft)]/50 ring-1 ring-[var(--color-primary)]"
              : "border-[var(--color-border)] bg-[var(--color-surface)] hover:border-stone-300"
          }`}
        >
          <label
            htmlFor="topic-mode-new"
            className="flex min-h-[44px] cursor-pointer items-start gap-3"
          >
            <input
              id="topic-mode-new"
              type="radio"
              name="topic-mode"
              value="new_topic"
              checked={state.topicMode === "new_topic"}
              onChange={() => selectTopicMode("new_topic")}
              className="mt-1 h-4 w-4 shrink-0 accent-[var(--color-primary)]"
            />
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[var(--color-primary-soft)] text-[var(--color-primary)]">
              <Sparkles className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0 flex-1">
              <span className="block text-base font-semibold text-[var(--color-ink)]">
                Nhập đề tài mới
              </span>
              <span className="block text-sm text-[var(--color-ink-muted)]">
                Tự động trích xuất thuật ngữ từ bài giảng và tra cứu Wikipedia
                để bạn duyệt trước khi chuyển đổi.
              </span>
            </div>
          </label>

          {state.topicMode === "new_topic" && (
            <div className="mt-4 space-y-3.5 pl-7 sm:pl-10">
              <div className="space-y-1.5">
                <label
                  htmlFor="new-topic-input"
                  className="block text-sm font-medium text-[var(--color-ink)]"
                >
                  Tên đề tài
                </label>
                <input
                  id="new-topic-input"
                  type="text"
                  value={state.newTopic}
                  onChange={(e) =>
                    dispatch({ type: "SET_NEW_TOPIC", value: e.target.value })
                  }
                  placeholder="Ví dụ: Kinh tế vĩ mô, Giải phẫu học"
                  className="min-h-[44px] w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3.5 py-2.5 text-sm text-[var(--color-ink)] placeholder:text-stone-400 focus:border-[var(--color-primary)]"
                />
              </div>

              <div className="space-y-1">
                <label className="flex min-h-[44px] cursor-pointer items-center gap-2.5 text-sm text-[var(--color-ink)]">
                  <input
                    type="checkbox"
                    checked={state.useTranscript}
                    onChange={(e) =>
                      dispatch({
                        type: "SET_USE_TRANSCRIPT",
                        value: e.target.checked,
                      })
                    }
                    className="h-4 w-4 rounded accent-[var(--color-primary)]"
                  />
                  <span>Phát hiện thuật ngữ từ chính bản ghi</span>
                </label>

                <div>
                  <label
                    className={`flex min-h-[44px] items-center gap-2.5 text-sm ${
                      hasNewTopic
                        ? "cursor-pointer text-[var(--color-ink)]"
                        : "cursor-not-allowed text-[var(--color-ink-muted)]"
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
                      className="h-4 w-4 rounded accent-[var(--color-primary)] disabled:opacity-50"
                    />
                    <span>
                      Tra cứu thêm thuật ngữ trên Wikipedia theo đề tài
                    </span>
                  </label>
                  {!hasNewTopic && (
                    <p className="pl-6.5 text-xs text-[var(--color-ink-muted)]">
                      Nhập tên đề tài ở trên để bật tra cứu Wikipedia.
                    </p>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Card 3: Skip Topic */}
        <div
          className={`rounded-2xl border p-4 transition-colors sm:p-5 ${
            state.topicMode === "skip"
              ? "border-[var(--color-primary)] bg-[var(--color-primary-soft)]/50 ring-1 ring-[var(--color-primary)]"
              : "border-[var(--color-border)] bg-[var(--color-surface)] hover:border-stone-300"
          }`}
        >
          <label
            htmlFor="topic-mode-skip"
            className="flex min-h-[44px] cursor-pointer items-start gap-3"
          >
            <input
              id="topic-mode-skip"
              type="radio"
              name="topic-mode"
              value="skip"
              checked={state.topicMode === "skip"}
              onChange={() => selectTopicMode("skip")}
              className="mt-1 h-4 w-4 shrink-0 accent-[var(--color-primary)]"
            />
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[var(--color-surface-muted)] text-[var(--color-ink-muted)]">
              <FastForward className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0 flex-1">
              <span className="block text-base font-semibold text-[var(--color-ink)]">
                Bỏ qua chủ đề
              </span>
              <span className="block text-sm text-[var(--color-ink-muted)]">
                Bỏ qua bước chuẩn bị thuật ngữ và chuyển thẳng sang nhận dạng,
                hậu xử lý bài giảng.
              </span>
            </div>
          </label>
        </div>
      </fieldset>

      {/* Keep original terms */}
      <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-2">
        <label className="flex min-h-[44px] cursor-pointer items-center gap-3 text-sm font-medium text-[var(--color-ink)]">
          <input
            type="checkbox"
            checked={state.keepOriginal}
            onChange={(e) =>
              dispatch({ type: "SET_KEEP_ORIGINAL", value: e.target.checked })
            }
            className="h-4 w-4 shrink-0 rounded accent-[var(--color-primary)]"
          />
          <span>Giữ nguyên thuật ngữ gốc (không dịch sang tiếng Việt)</span>
        </label>
      </div>

      {/* Collapsible Advanced Options */}
      <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)]">
        <button
          type="button"
          aria-expanded={showAdvanced}
          aria-controls="step-topic-advanced-panel"
          onClick={() => setShowAdvanced((prev) => !prev)}
          className="flex min-h-[48px] w-full items-center justify-between gap-3 px-4 py-3 text-left text-sm font-semibold text-[var(--color-ink)] transition-colors hover:bg-[var(--color-surface-muted)]/60"
        >
          <span className="flex items-center gap-2.5">
            <SlidersHorizontal
              className="h-4 w-4 text-[var(--color-primary)]"
              aria-hidden="true"
            />
            <span>Tùy chọn thêm</span>
            {configuredOptionalCount > 0 && (
              <span className="inline-flex items-center rounded-full bg-[var(--color-primary-soft)] px-2.5 py-0.5 text-xs font-semibold text-[var(--color-primary)] tabular-nums">
                {configuredOptionalCount} mục
              </span>
            )}
          </span>
          <ChevronDown
            className={`h-4 w-4 text-[var(--color-ink-muted)] transition-transform ${
              showAdvanced ? "rotate-180" : ""
            }`}
            aria-hidden="true"
          />
        </button>

        {showAdvanced && (
          <div
            id="step-topic-advanced-panel"
            className="space-y-6 border-t border-[var(--color-border)] p-4 sm:p-5"
          >
            {/* Read Mode */}
            <fieldset className="space-y-2.5">
              <legend className="text-sm font-semibold text-[var(--color-ink)]">
                Chế độ bản đọc
              </legend>
              <div className="grid gap-2.5 sm:grid-cols-2">
                {(
                  [
                    {
                      value: "smooth" as ReadMode,
                      title: "Mượt mà",
                      desc: "Bỏ từ đệm, chia đoạn văn (mặc định)",
                    },
                    {
                      value: "verbatim" as ReadMode,
                      title: "Nguyên văn",
                      desc: "Chỉ sửa chính tả và dấu câu",
                    },
                  ] as const
                ).map((opt) => {
                  const selected = state.readMode === opt.value;
                  return (
                    <label
                      key={opt.value}
                      className={`flex min-h-[44px] cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors ${
                        selected
                          ? "border-[var(--color-primary)] bg-[var(--color-primary-soft)]/50"
                          : "border-[var(--color-border)] bg-[var(--color-surface)] hover:border-stone-300"
                      }`}
                    >
                      <input
                        type="radio"
                        name="read-mode"
                        value={opt.value}
                        checked={selected}
                        onChange={() =>
                          dispatch({ type: "SET_READ_MODE", value: opt.value })
                        }
                        className="mt-1 h-4 w-4 shrink-0 accent-[var(--color-primary)]"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block text-sm font-semibold text-[var(--color-ink)]">
                          {opt.title}
                        </span>
                        <span className="block text-xs text-[var(--color-ink-muted)]">
                          {opt.desc}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </fieldset>

            {/* User Terms CSV/TXT (Always enabled) */}
            <div className="space-y-2.5">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                <div className="space-y-0.5">
                  <label
                    htmlFor="user-terms-input"
                    className="flex items-center gap-2 text-sm font-semibold text-[var(--color-ink)]"
                  >
                    <FileSpreadsheet
                      className="h-4 w-4 text-[var(--color-primary)]"
                      aria-hidden="true"
                    />
                    <span>Danh sách thuật ngữ riêng (.csv / .txt)</span>
                  </label>
                  <p className="text-xs text-[var(--color-ink-muted)]">
                    Bổ sung danh sách thuật ngữ ưu tiên của bạn — dùng được ở
                    mọi chế độ chủ đề.
                  </p>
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
                    className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3.5 py-2 text-xs font-semibold text-[var(--color-ink)] transition-colors hover:bg-[var(--color-surface-muted)] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {uploadingTerms ? (
                      <Loader2
                        className="h-4 w-4 animate-spin"
                        aria-hidden="true"
                      />
                    ) : (
                      <Upload className="h-4 w-4" aria-hidden="true" />
                    )}
                    <span>
                      {uploadingTerms ? "Đang tải lên…" : "Tải tệp thuật ngữ"}
                    </span>
                  </button>
                </div>
              </div>

              {state.userTermsInfo && (
                <div className="flex flex-wrap items-center gap-2 rounded-xl border border-teal-200 bg-[var(--color-verified-soft)] px-3.5 py-2 text-xs text-[var(--color-verified)]">
                  <CheckCircle2
                    className="h-4 w-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span className="font-semibold wrap-anywhere">
                    {state.userTermsInfo.filename}
                  </span>
                  <span aria-hidden="true">·</span>
                  <span className="tabular-nums">
                    Đã nạp {state.userTermsInfo.count} thuật ngữ
                  </span>
                </div>
              )}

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

            {/* Reference Document (.txt / .md / .pdf, max 20 MB) */}
            <div className="space-y-2.5 border-t border-[var(--color-border)] pt-5">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                <div className="space-y-0.5">
                  <label
                    htmlFor="reference-doc-input"
                    className={`flex items-center gap-2 text-sm font-semibold ${
                      state.useTranscript
                        ? "text-[var(--color-ink)]"
                        : "text-[var(--color-ink-muted)]"
                    }`}
                  >
                    <FileText
                      className="h-4 w-4 text-[var(--color-primary)]"
                      aria-hidden="true"
                    />
                    <span>
                      Tài liệu tham khảo (.txt / .md / .pdf, tối đa 20 MB)
                    </span>
                  </label>
                  <p className="text-xs text-[var(--color-ink-muted)]">
                    {state.useTranscript
                      ? "Tải slide hoặc giáo trình để trích xuất thêm thuật ngữ chính xác hơn."
                      : "Chỉ dùng khi bật 'Phát hiện thuật ngữ từ chính bản ghi'"}
                  </p>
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
                    className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3.5 py-2 text-xs font-semibold text-[var(--color-ink)] transition-colors hover:bg-[var(--color-surface-muted)] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {uploadingDoc ? (
                      <Loader2
                        className="h-4 w-4 animate-spin"
                        aria-hidden="true"
                      />
                    ) : (
                      <Upload className="h-4 w-4" aria-hidden="true" />
                    )}
                    <span>
                      {uploadingDoc ? "Đang trích xuất…" : "Tải tài liệu"}
                    </span>
                  </button>
                </div>
              </div>

              {state.referenceDocInfo && (
                <div className="flex flex-wrap items-center gap-2 rounded-xl border border-teal-200 bg-[var(--color-verified-soft)] px-3.5 py-2 text-xs text-[var(--color-verified)]">
                  <CheckCircle2
                    className="h-4 w-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span className="font-semibold wrap-anywhere">
                    {state.referenceDocInfo.filename}
                  </span>
                  <span aria-hidden="true">·</span>
                  <span className="tabular-nums">
                    Đã trích {state.referenceDocInfo.chars} ký tự
                  </span>
                </div>
              )}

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
        )}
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

      <footer className="space-y-2.5 border-t border-[var(--color-border)] pt-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            onClick={onBack}
            disabled={isSubmitting}
            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-5 py-2.5 text-sm font-semibold text-[var(--color-ink)] transition-colors hover:bg-[var(--color-surface-muted)] disabled:cursor-not-allowed disabled:opacity-50"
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
            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl bg-[var(--color-primary)] px-6 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-[var(--color-primary-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isSubmitting ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : null}
            <span>{primaryCtaLabel}</span>
            {!isSubmitting ? (
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            ) : null}
          </button>
        </div>

        {!canProceed && !isSubmitting && (
          <p className="text-right text-xs text-[var(--color-ink-muted)]">
            Hãy chọn một lĩnh vực có sẵn, nhập đề tài mới hoặc chọn Bỏ qua để
            tiếp tục.
          </p>
        )}
      </footer>
    </section>
  );
}
