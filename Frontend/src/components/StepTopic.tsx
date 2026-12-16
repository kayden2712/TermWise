import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent, JSX } from "react";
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
import { apiClient, toUserError } from "../api/client";
import type {
  ApiClient,
  DomainItem,
  ErrorResponse,
  ReadMode,
  TopicMode,
  WizardState,
} from "../api/types";
import {
  canProceedFromTopic,
  computeNeedsPrepare,
} from "../hooks/useWizardState";
import { ErrorAlert } from "./ErrorAlert";

export interface StepTopicProps {
  sessionId: string;
  topicMode: TopicMode;
  selectedDomain: string | null;
  newTopic: string;
  useWiki: boolean;
  useTranscript: boolean;
  keepOriginal: boolean;
  readMode: ReadMode;
  userTermsInfo: WizardState["userTermsInfo"];
  referenceDocInfo: WizardState["referenceDocInfo"];
  isSubmitting?: boolean;
  submitError?: ErrorResponse | null;
  client?: Pick<
    ApiClient,
    "getDomains" | "uploadUserTerms" | "uploadReferenceDoc"
  >;
  onTopicModeChange: (mode: TopicMode) => void;
  onSelectedDomainChange: (domain: string | null) => void;
  onNewTopicChange: (topic: string) => void;
  onUseWikiChange: (value: boolean) => void;
  onUseTranscriptChange: (value: boolean) => void;
  onKeepOriginalChange: (value: boolean) => void;
  onReadModeChange: (mode: ReadMode) => void;
  onUserTermsUploaded: (info: { filename: string; count: number }) => void;
  onReferenceDocUploaded: (info: { filename: string; chars: number }) => void;
  onBack: () => void;
  onSubmit: () => void;
}

function isAbortError(err: unknown): boolean {
  if (err instanceof DOMException && err.name === "AbortError") {
    return true;
  }
  return (
    typeof err === "object" &&
    err !== null &&
    "name" in err &&
    (err as { name?: unknown }).name === "AbortError"
  );
}

export function StepTopic({
  sessionId,
  topicMode,
  selectedDomain,
  newTopic,
  useWiki,
  useTranscript,
  keepOriginal,
  readMode,
  userTermsInfo,
  referenceDocInfo,
  isSubmitting = false,
  submitError = null,
  client = apiClient,
  onTopicModeChange,
  onSelectedDomainChange,
  onNewTopicChange,
  onUseWikiChange,
  onUseTranscriptChange,
  onKeepOriginalChange,
  onReadModeChange,
  onUserTermsUploaded,
  onReferenceDocUploaded,
  onBack,
  onSubmit,
}: StepTopicProps): JSX.Element {
  const termsInputRef = useRef<HTMLInputElement>(null);
  const docInputRef = useRef<HTMLInputElement>(null);
  const lastTermsFileRef = useRef<File | null>(null);
  const lastDocFileRef = useRef<File | null>(null);
  const isMountedRef = useRef(true);

  const [domains, setDomains] = useState<DomainItem[]>([]);
  const [domainsLoading, setDomainsLoading] = useState(true);
  const [domainsError, setDomainsError] = useState<ErrorResponse | null>(null);
  const [domainsReloadKey, setDomainsReloadKey] = useState(0);

  const [showAdvanced, setShowAdvanced] = useState(false);

  const [isUploadingTerms, setIsUploadingTerms] = useState(false);
  const [termsError, setTermsError] = useState<ErrorResponse | null>(null);

  const [isUploadingDoc, setIsUploadingDoc] = useState(false);
  const [docError, setDocError] = useState<ErrorResponse | null>(null);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setDomainsLoading(true);
    setDomainsError(null);

    client
      .getDomains(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted && isMountedRef.current) {
          setDomains(res.domains);
          setDomainsLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || isAbortError(err)) {
          return;
        }
        if (isMountedRef.current) {
          setDomainsError(toUserError(err));
          setDomainsLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [client, domainsReloadKey]);

  const uploadTermsFile = useCallback(
    async (file: File) => {
      lastTermsFileRef.current = file;
      setTermsError(null);
      setIsUploadingTerms(true);
      try {
        const res = await client.uploadUserTerms(sessionId, file);
        if (isMountedRef.current) {
          onUserTermsUploaded({ filename: file.name, count: res.count });
        }
      } catch (err) {
        if (isMountedRef.current) {
          setTermsError(toUserError(err));
        }
      } finally {
        if (isMountedRef.current) {
          setIsUploadingTerms(false);
        }
      }
    },
    [client, onUserTermsUploaded, sessionId]
  );

  const uploadDocFile = useCallback(
    async (file: File) => {
      lastDocFileRef.current = file;
      setDocError(null);
      setIsUploadingDoc(true);
      try {
        const res = await client.uploadReferenceDoc(sessionId, file);
        if (isMountedRef.current) {
          onReferenceDocUploaded({ filename: file.name, chars: res.chars });
        }
      } catch (err) {
        if (isMountedRef.current) {
          setDocError(toUserError(err));
        }
      } finally {
        if (isMountedRef.current) {
          setIsUploadingDoc(false);
        }
      }
    },
    [client, onReferenceDocUploaded, sessionId]
  );

  const handleTermsInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) {
      void uploadTermsFile(file);
    }
  };

  const handleDocInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file && useTranscript) {
      void uploadDocFile(file);
    }
  };

  const handleSelectDomain = (domainId: string) => {
    if (topicMode !== "existing") {
      onTopicModeChange("existing");
    }
    onSelectedDomainChange(domainId);
  };

  const trimmedNewTopic = newTopic.trim();
  const canProceed = canProceedFromTopic({
    topicMode,
    selectedDomain,
    newTopic,
    useWiki,
    useTranscript,
  });
  const needsPrepare = computeNeedsPrepare({
    topicMode,
    newTopic,
    useWiki,
    useTranscript,
  });

  const configuredAdvancedCount =
    (readMode !== "smooth" ? 1 : 0) +
    (userTermsInfo !== null ? 1 : 0) +
    (referenceDocInfo !== null ? 1 : 0);

  const primaryCtaLabel = needsPrepare
    ? "Chuẩn bị thuật ngữ"
    : "Bắt đầu chuyển đổi";

  const docDisabled = !useTranscript || isUploadingDoc;

  return (
    <section className="space-y-6 font-sans text-ink">
      <div className="space-y-1.5">
        <h2
          tabIndex={-1}
          className="font-serif text-2xl font-semibold tracking-tight text-ink focus:outline-none sm:text-3xl"
        >
          Chọn chủ đề và cách xử lý thuật ngữ
        </h2>
        <p className="text-sm text-ink-muted sm:text-base">
          Chọn gói thuật ngữ phù hợp để nhận diện chính xác thuật ngữ chuyên
          ngành trong bài giảng.
        </p>
      </div>

      {/* 3 Selectable Mode Cards */}
      <fieldset className="space-y-3 border-0 p-0">
        <legend className="sr-only">Chế độ chọn chủ đề thuật ngữ</legend>

        <div role="radiogroup" aria-label="Chế độ chọn chủ đề" className="space-y-3">
          {/* Card 1: Existing Domain */}
          <div
            className={`rounded-2xl border p-4 transition-colors duration-200 sm:p-5 ${
              topicMode === "existing"
                ? "border-primary bg-primary-soft/50 shadow-xs"
                : "border-border bg-surface hover:border-primary/40"
            }`}
          >
            <label className="flex min-h-[44px] cursor-pointer items-start gap-3">
              <input
                type="radio"
                name="topic-mode"
                value="existing"
                checked={topicMode === "existing"}
                onChange={() => onTopicModeChange("existing")}
                className="mt-1 h-4 w-4 shrink-0 cursor-pointer accent-primary"
              />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <BookOpen
                    className={`h-5 w-5 shrink-0 ${
                      topicMode === "existing"
                        ? "text-primary"
                        : "text-ink-muted"
                    }`}
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <span className="text-base font-semibold text-ink">
                    Chọn lĩnh vực có sẵn
                  </span>
                </div>
                <p className="mt-1 text-sm text-ink-muted">
                  Dùng bộ thuật ngữ có sẵn để chuyển đổi trực tiếp, không cần
                  qua bước chuẩn bị.
                </p>
              </div>
            </label>

            <div className="mt-4 space-y-3 pl-7">
              {domainsLoading ? (
                <div
                  aria-label="Đang tải danh sách lĩnh vực"
                  className="flex flex-wrap gap-2"
                >
                  <div className="h-11 w-36 animate-pulse rounded-xl bg-surface-muted" />
                  <div className="h-11 w-40 animate-pulse rounded-xl bg-surface-muted" />
                  <div className="h-11 w-32 animate-pulse rounded-xl bg-surface-muted" />
                </div>
              ) : domainsError ? (
                <div className="rounded-xl border border-warning/30 bg-warning-soft p-3.5 text-sm text-ink">
                  <div className="flex items-start gap-2.5">
                    <AlertTriangle
                      className="mt-0.5 h-4 w-4 shrink-0 text-warning"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <p className="font-medium text-warning">
                        {domainsError.message_vi}
                      </p>
                      <p className="text-ink-muted">
                        {domainsError.hint_vi
                          ? `${domainsError.hint_vi} `
                          : ""}
                        Bạn vẫn có thể chọn &ldquo;Nhập đề tài mới&rdquo; hoặc
                        &ldquo;Bỏ qua chủ đề&rdquo; để tiếp tục.
                      </p>
                      <button
                        type="button"
                        onClick={() => setDomainsReloadKey((k) => k + 1)}
                        className="inline-flex min-h-[44px] cursor-pointer items-center gap-1.5 rounded-lg border border-warning/30 bg-surface px-3 py-1.5 text-xs font-medium text-warning transition-colors duration-200 hover:bg-warning hover:text-white"
                      >
                        <RefreshCw
                          className="h-3.5 w-3.5"
                          strokeWidth={1.75}
                          aria-hidden="true"
                        />
                        <span>Tải lại danh sách</span>
                      </button>
                    </div>
                  </div>
                </div>
              ) : domains.length === 0 ? (
                <p className="text-sm text-ink-muted">
                  Chưa có gói lĩnh vực nào được cài sẵn. Bạn có thể chọn
                  &ldquo;Nhập đề tài mới&rdquo; hoặc &ldquo;Bỏ qua chủ đề&rdquo;.
                </p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {domains.map((domain) => {
                    const isSelected =
                      topicMode === "existing" && selectedDomain === domain.id;
                    return (
                      <button
                        key={domain.id}
                        type="button"
                        aria-pressed={isSelected}
                        onClick={() => handleSelectDomain(domain.id)}
                        className={`inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-xl border px-3.5 py-2 text-sm transition-colors duration-200 ${
                          isSelected
                            ? "border-primary bg-primary text-white font-semibold shadow-xs"
                            : "border-border bg-surface text-ink hover:border-primary/50 hover:bg-primary-soft/60"
                        }`}
                      >
                        <span className="wrap-anywhere">{domain.name}</span>
                        <span
                          className={`rounded-md px-2 py-0.5 text-xs tabular-nums ${
                            isSelected
                              ? "bg-white/20 text-white"
                              : "bg-surface-muted text-ink-muted"
                          }`}
                        >
                          {domain.term_count} thuật ngữ
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              {topicMode === "existing" && (
                <label className="flex min-h-[44px] cursor-pointer items-center gap-2.5 pt-1 text-sm text-ink">
                  <input
                    type="checkbox"
                    checked={useTranscript}
                    onChange={(e) => onUseTranscriptChange(e.target.checked)}
                    className="h-4 w-4 shrink-0 cursor-pointer accent-primary"
                  />
                  <span>Phát hiện thêm thuật ngữ từ chính bản ghi</span>
                </label>
              )}
            </div>
          </div>

          {/* Card 2: New Topic */}
          <div
            className={`rounded-2xl border p-4 transition-colors duration-200 sm:p-5 ${
              topicMode === "new_topic"
                ? "border-primary bg-primary-soft/50 shadow-xs"
                : "border-border bg-surface hover:border-primary/40"
            }`}
          >
            <label className="flex min-h-[44px] cursor-pointer items-start gap-3">
              <input
                type="radio"
                name="topic-mode"
                value="new_topic"
                checked={topicMode === "new_topic"}
                onChange={() => onTopicModeChange("new_topic")}
                className="mt-1 h-4 w-4 shrink-0 cursor-pointer accent-primary"
              />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <Sparkles
                    className={`h-5 w-5 shrink-0 ${
                      topicMode === "new_topic"
                        ? "text-primary"
                        : "text-ink-muted"
                    }`}
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <span className="text-base font-semibold text-ink">
                    Nhập đề tài mới
                  </span>
                </div>
                <p className="mt-1 text-sm text-ink-muted">
                  Tự động gợi ý thuật ngữ từ bản ghi và/hoặc Wikipedia để bạn
                  duyệt trước khi chuyển đổi.
                </p>
              </div>
            </label>

            {topicMode === "new_topic" && (
              <div className="mt-4 space-y-3 pl-7">
                <div className="space-y-1.5">
                  <label
                    htmlFor="new-topic-input"
                    className="block text-sm font-medium text-ink"
                  >
                    Tên đề tài hoặc môn học
                  </label>
                  <input
                    id="new-topic-input"
                    type="text"
                    value={newTopic}
                    onChange={(e) => onNewTopicChange(e.target.value)}
                    placeholder="Ví dụ: Kinh tế vĩ mô, Giải phẫu học..."
                    className="min-h-[44px] w-full rounded-xl border border-border bg-surface px-3.5 py-2 text-base text-ink placeholder:text-ink-muted/70 transition-colors duration-200 focus:border-primary focus:outline-none"
                  />
                </div>

                <div className="space-y-1">
                  <label className="flex min-h-[44px] cursor-pointer items-center gap-2.5 text-sm text-ink">
                    <input
                      type="checkbox"
                      checked={useTranscript}
                      onChange={(e) => onUseTranscriptChange(e.target.checked)}
                      className="h-4 w-4 shrink-0 cursor-pointer accent-primary"
                    />
                    <span>Phát hiện thuật ngữ từ chính bản ghi</span>
                  </label>

                  <div>
                    <label
                      className={`flex min-h-[44px] items-center gap-2.5 text-sm ${
                        trimmedNewTopic === ""
                          ? "cursor-not-allowed text-ink-muted"
                          : "cursor-pointer text-ink"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={trimmedNewTopic !== "" && useWiki}
                        disabled={trimmedNewTopic === ""}
                        onChange={(e) => onUseWikiChange(e.target.checked)}
                        className="h-4 w-4 shrink-0 accent-primary disabled:cursor-not-allowed"
                      />
                      <span>
                        Tra cứu thêm thuật ngữ trên Wikipedia theo đề tài
                      </span>
                    </label>
                    {trimmedNewTopic === "" && (
                      <p className="pl-6 text-xs text-ink-muted">
                        Nhập tên đề tài ở trên để bật tra cứu Wikipedia.
                      </p>
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* Card 3: Skip */}
          <div
            className={`rounded-2xl border p-4 transition-colors duration-200 sm:p-5 ${
              topicMode === "skip"
                ? "border-primary bg-primary-soft/50 shadow-xs"
                : "border-border bg-surface hover:border-primary/40"
            }`}
          >
            <label className="flex min-h-[44px] cursor-pointer items-start gap-3">
              <input
                type="radio"
                name="topic-mode"
                value="skip"
                checked={topicMode === "skip"}
                onChange={() => onTopicModeChange("skip")}
                className="mt-1 h-4 w-4 shrink-0 cursor-pointer accent-primary"
              />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <FastForward
                    className={`h-5 w-5 shrink-0 ${
                      topicMode === "skip" ? "text-primary" : "text-ink-muted"
                    }`}
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <span className="text-base font-semibold text-ink">
                    Bỏ qua chủ đề
                  </span>
                </div>
                <p className="mt-1 text-sm text-ink-muted">
                  Chuyển đổi trực tiếp không dùng gói thuật ngữ và bỏ qua bước
                  chuẩn bị thuật ngữ.
                </p>
              </div>
            </label>
          </div>
        </div>
      </fieldset>

      {/* Default-ON Keep Original Toggle */}
      <div className="rounded-xl border border-border bg-surface px-4 py-3">
        <label className="flex min-h-[44px] cursor-pointer items-center gap-3 text-sm font-medium text-ink">
          <input
            type="checkbox"
            checked={keepOriginal}
            onChange={(e) => onKeepOriginalChange(e.target.checked)}
            className="h-4 w-4 shrink-0 cursor-pointer accent-primary"
          />
          <span>Giữ nguyên thuật ngữ gốc (không dịch sang tiếng Việt)</span>
        </label>
      </div>

      {/* Collapsible Advanced Options */}
      <div className="rounded-2xl border border-border bg-surface">
        <button
          type="button"
          aria-expanded={showAdvanced}
          aria-controls="advanced-options-panel"
          onClick={() => setShowAdvanced((prev) => !prev)}
          className="flex min-h-[48px] w-full cursor-pointer items-center justify-between gap-3 rounded-2xl px-4 py-3 text-left transition-colors duration-200 hover:bg-surface-muted/60"
        >
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            <SlidersHorizontal
              className="h-4 w-4 shrink-0 text-primary"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span className="text-sm font-semibold text-ink">
              Tùy chọn thêm
            </span>
            {configuredAdvancedCount > 0 && (
              <span className="rounded-full bg-primary-soft px-2.5 py-0.5 text-xs font-semibold text-primary tabular-nums">
                Đã cấu hình {configuredAdvancedCount} mục
              </span>
            )}
          </div>
          <ChevronDown
            className={`h-4 w-4 shrink-0 text-ink-muted transition-transform duration-200 ${
              showAdvanced ? "rotate-180" : ""
            }`}
            strokeWidth={1.75}
            aria-hidden="true"
          />
        </button>

        {showAdvanced && (
          <div
            id="advanced-options-panel"
            className="space-y-5 border-t border-border px-4 py-5 sm:px-5"
          >
            {/* Read Mode */}
            <fieldset className="space-y-2.5 border-0 p-0">
              <legend className="text-sm font-semibold text-ink">
                Chế độ bản đọc
              </legend>
              <div
                role="radiogroup"
                aria-label="Chế độ bản đọc"
                className="grid gap-2.5 sm:grid-cols-2"
              >
                <label
                  className={`flex min-h-[44px] cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors duration-200 ${
                    readMode === "smooth"
                      ? "border-primary bg-primary-soft/50"
                      : "border-border bg-surface hover:border-primary/40"
                  }`}
                >
                  <input
                    type="radio"
                    name="read-mode"
                    value="smooth"
                    checked={readMode === "smooth"}
                    onChange={() => onReadModeChange("smooth")}
                    className="mt-1 h-4 w-4 shrink-0 cursor-pointer accent-primary"
                  />
                  <div>
                    <span className="block text-sm font-semibold text-ink">
                      Mượt mà
                    </span>
                    <span className="block text-xs text-ink-muted">
                      Bỏ từ đệm, chia đoạn văn dễ đọc
                    </span>
                  </div>
                </label>

                <label
                  className={`flex min-h-[44px] cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors duration-200 ${
                    readMode === "verbatim"
                      ? "border-primary bg-primary-soft/50"
                      : "border-border bg-surface hover:border-primary/40"
                  }`}
                >
                  <input
                    type="radio"
                    name="read-mode"
                    value="verbatim"
                    checked={readMode === "verbatim"}
                    onChange={() => onReadModeChange("verbatim")}
                    className="mt-1 h-4 w-4 shrink-0 cursor-pointer accent-primary"
                  />
                  <div>
                    <span className="block text-sm font-semibold text-ink">
                      Nguyên văn
                    </span>
                    <span className="block text-xs text-ink-muted">
                      Chỉ sửa chính tả và dấu câu
                    </span>
                  </div>
                </label>
              </div>
            </fieldset>

            {/* User Terms (.csv / .txt) — ALWAYS enabled */}
            <div className="space-y-2.5 border-t border-border pt-4">
              <div className="flex items-start gap-2.5">
                <FileSpreadsheet
                  className="mt-0.5 h-5 w-5 shrink-0 text-primary"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
                <div className="min-w-0 flex-1 space-y-1">
                  <p className="text-sm font-semibold text-ink">
                    Thuật ngữ riêng (.csv / .txt)
                  </p>
                  <p className="text-xs text-ink-muted">
                    Áp dụng ở mọi chế độ (kể cả khi bỏ qua chủ đề), tối đa 20 MB.
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 pl-7">
                <label htmlFor="user-terms-input" className="sr-only">
                  Tải danh sách thuật ngữ riêng
                </label>
                <input
                  id="user-terms-input"
                  ref={termsInputRef}
                  type="file"
                  accept=".csv,.txt"
                  disabled={isUploadingTerms}
                  onChange={handleTermsInputChange}
                  className="sr-only"
                />
                <button
                  type="button"
                  disabled={isUploadingTerms}
                  onClick={() => termsInputRef.current?.click()}
                  className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-xl border border-border bg-surface-muted px-4 py-2 text-sm font-medium text-ink transition-colors duration-200 hover:border-primary/40 hover:bg-primary-soft hover:text-primary disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isUploadingTerms ? (
                    <Loader2
                      className="h-4 w-4 animate-spin"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                  ) : (
                    <Upload
                      className="h-4 w-4"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                  )}
                  <span>
                    {isUploadingTerms
                      ? "Đang nạp thuật ngữ..."
                      : userTermsInfo
                        ? "Đổi tệp thuật ngữ"
                        : "Chọn tệp thuật ngữ (.csv, .txt)"}
                  </span>
                </button>

                {userTermsInfo && (
                  <div className="flex min-w-0 items-center gap-1.5 text-sm text-verified">
                    <CheckCircle2
                      className="h-4 w-4 shrink-0"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                    <span className="font-medium tabular-nums">
                      {userTermsInfo.count} thuật ngữ đã nạp
                    </span>
                    <span className="text-xs text-ink-muted wrap-anywhere">
                      ({userTermsInfo.filename})
                    </span>
                  </div>
                )}
              </div>

              {termsError && (
                <div className="pl-7">
                  <ErrorAlert
                    error={termsError}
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
                </div>
              )}
            </div>

            {/* Reference Doc (.txt / .md / .pdf) — DISABLED when !useTranscript */}
            <div className="space-y-2.5 border-t border-border pt-4">
              <div className="flex items-start gap-2.5">
                <FileText
                  className={`mt-0.5 h-5 w-5 shrink-0 ${
                    useTranscript ? "text-primary" : "text-ink-muted"
                  }`}
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
                <div className="min-w-0 flex-1 space-y-1">
                  <p className="text-sm font-semibold text-ink">
                    Tài liệu tham khảo (.txt / .md / .pdf, tối đa 20 MB)
                  </p>
                  {!useTranscript ? (
                    <p className="text-xs font-medium text-warning">
                      Chỉ dùng khi bật &apos;Phát hiện thuật ngữ từ chính bản
                      ghi&apos;
                    </p>
                  ) : (
                    <p className="text-xs text-ink-muted">
                      Slide bài giảng hoặc giáo trình giúp phát hiện đúng chính
                      tả thuật ngữ chuyên ngành.
                    </p>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 pl-7">
                <label htmlFor="reference-doc-input" className="sr-only">
                  Tải tài liệu tham khảo
                </label>
                <input
                  id="reference-doc-input"
                  ref={docInputRef}
                  type="file"
                  accept=".txt,.md,.pdf"
                  disabled={docDisabled}
                  onChange={handleDocInputChange}
                  className="sr-only"
                />
                <button
                  type="button"
                  disabled={docDisabled}
                  onClick={() => docInputRef.current?.click()}
                  className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-xl border border-border bg-surface-muted px-4 py-2 text-sm font-medium text-ink transition-colors duration-200 hover:border-primary/40 hover:bg-primary-soft hover:text-primary disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isUploadingDoc ? (
                    <Loader2
                      className="h-4 w-4 animate-spin"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                  ) : (
                    <Upload
                      className="h-4 w-4"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                  )}
                  <span>
                    {isUploadingDoc
                      ? "Đang trích tài liệu..."
                      : referenceDocInfo
                        ? "Đổi tài liệu tham khảo"
                        : "Chọn tài liệu (.txt, .md, .pdf)"}
                  </span>
                </button>

                {referenceDocInfo && (
                  <div className="flex min-w-0 items-center gap-1.5 text-sm text-verified">
                    <CheckCircle2
                      className="h-4 w-4 shrink-0"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                    <span className="font-medium tabular-nums">
                      {referenceDocInfo.chars} ký tự đã trích
                    </span>
                    <span className="text-xs text-ink-muted wrap-anywhere">
                      ({referenceDocInfo.filename})
                    </span>
                  </div>
                )}
              </div>

              {docError && (
                <div className="pl-7">
                  <ErrorAlert
                    error={docError}
                    onRetry={
                      lastDocFileRef.current && useTranscript
                        ? () => {
                            if (lastDocFileRef.current) {
                              void uploadDocFile(lastDocFileRef.current);
                            }
                          }
                        : undefined
                    }
                  />
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {submitError && (
        <ErrorAlert
          error={submitError}
          onRetry={canProceed && !isSubmitting ? onSubmit : undefined}
        />
      )}

      {/* Footer Actions */}
      <div className="space-y-2 border-t border-border pt-5">
        <div className="flex flex-col-reverse gap-3 sm:flex-row sm:items-center sm:justify-between">
          <button
            type="button"
            onClick={onBack}
            disabled={isSubmitting}
            className="inline-flex min-h-[44px] w-full cursor-pointer items-center justify-center gap-2 rounded-xl border border-border bg-surface px-4 py-2.5 text-sm font-medium text-ink transition-colors duration-200 hover:bg-surface-muted disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
          >
            <ArrowLeft
              className="h-4 w-4 shrink-0"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span>Quay lại tải tệp</span>
          </button>

          <button
            type="button"
            onClick={onSubmit}
            disabled={!canProceed || isSubmitting}
            aria-busy={isSubmitting || undefined}
            className="inline-flex min-h-[44px] w-full cursor-pointer items-center justify-center gap-2 rounded-xl bg-primary px-6 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors duration-200 hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
          >
            {isSubmitting ? (
              <Loader2
                className="h-4 w-4 shrink-0 animate-spin"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            ) : (
              <ArrowRight
                className="h-4 w-4 shrink-0"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            )}
            <span>{primaryCtaLabel}</span>
          </button>
        </div>

        {!canProceed && !isSubmitting && (
          <p className="text-right text-xs text-ink-muted">
            Chọn một lĩnh vực có sẵn, nhập đề tài mới hoặc chọn Bỏ qua để tiếp
            tục.
          </p>
        )}
      </div>
    </section>
  );
}
