import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, DragEvent, JSX } from "react";
import {
  ArrowRight,
  CheckCircle2,
  FileAudio,
  RefreshCw,
  UploadCloud,
} from "lucide-react";
import { apiClient, toUserError } from "../api/client";
import type {
  ApiClient,
  ErrorResponse,
  UploadProgressInfo,
  WizardState,
} from "../api/types";
import { formatDuration } from "../hooks/useWizardState";
import { ErrorAlert } from "./ErrorAlert";
import { PrivacyBanner } from "./PrivacyBanner";

export interface StepUploadProps {
  sessionId: string | null;
  uploadedFile: WizardState["uploadedFile"];
  client?: Pick<ApiClient, "createSession" | "uploadAudioFile">;
  onSessionCreated: (sessionId: string) => void;
  onFileUploaded: (info: {
    filename: string;
    duration: number;
    sizeBytes: number;
  }) => void;
  onNext: () => void;
}

function formatSizeMb(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return "0.0 MB";
  }
  const mb = bytes / (1024 * 1024);
  if (mb < 0.1) {
    return `${Math.max(0.01, mb).toFixed(2)} MB`;
  }
  return `${mb.toFixed(1)} MB`;
}

export function StepUpload({
  sessionId,
  uploadedFile,
  client = apiClient,
  onSessionCreated,
  onFileUploaded,
  onNext,
}: StepUploadProps): JSX.Element {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const lastFileRef = useRef<File | null>(null);
  const sessionIdRef = useRef<string | null>(sessionId);
  const prevSessionIdRef = useRef<string | null>(sessionId);
  const uploadTokenRef = useRef(0);
  const isMountedRef = useRef(true);

  const [isDragOver, setIsDragOver] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadingFilename, setUploadingFilename] = useState("");
  const [progress, setProgress] = useState<UploadProgressInfo>({
    loaded: 0,
    total: 0,
    percent: 0,
  });
  const [uploadError, setUploadError] = useState<ErrorResponse | null>(null);

  useEffect(() => {
    const prevSessionId = prevSessionIdRef.current;
    prevSessionIdRef.current = sessionId;
    sessionIdRef.current = sessionId;
    if (prevSessionId !== null && sessionId !== prevSessionId) {
      uploadTokenRef.current += 1;
      setIsUploading(false);
      setUploadingFilename("");
      setUploadError(null);
      setProgress({ loaded: 0, total: 0, percent: 0 });
      lastFileRef.current = null;
    }
  }, [sessionId]);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const uploadFile = async (file: File): Promise<void> => {
    if (isUploading) {
      return;
    }
    const token = ++uploadTokenRef.current;
    const isCurrentUpload = () =>
      isMountedRef.current && uploadTokenRef.current === token;

    lastFileRef.current = file;
    setUploadError(null);
    setIsUploading(true);
    setUploadingFilename(file.name);
    setProgress({ loaded: 0, total: file.size, percent: 0 });

    try {
      let activeSessionId = sessionIdRef.current;
      if (!activeSessionId) {
        const created = await client.createSession();
        if (!isCurrentUpload()) {
          return;
        }
        activeSessionId = created.session_id;
        sessionIdRef.current = activeSessionId;
        onSessionCreated(activeSessionId);
      }

      const response = await client.uploadAudioFile(
        activeSessionId,
        file,
        (info) => {
          if (isCurrentUpload()) {
            setProgress(info);
          }
        }
      );

      if (isCurrentUpload()) {
        onFileUploaded({
          filename: response.filename || file.name,
          duration: response.duration,
          sizeBytes: file.size,
        });
      }
    } catch (err) {
      if (isCurrentUpload()) {
        setUploadError(toUserError(err));
      }
    } finally {
      if (isCurrentUpload()) {
        setIsUploading(false);
      }
    }
  };

  const handleOpenPicker = () => {
    if (!isUploading) {
      fileInputRef.current?.click();
    }
  };

  const handleInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) {
      void uploadFile(file);
    }
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    if (!isUploading) {
      setIsDragOver(true);
    }
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) {
      return;
    }
    setIsDragOver(false);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragOver(false);
    if (isUploading) {
      return;
    }
    const file = event.dataTransfer.files?.[0];
    if (file) {
      void uploadFile(file);
    }
  };

  const handleRetry = () => {
    if (lastFileRef.current) {
      void uploadFile(lastFileRef.current);
    }
  };

  return (
    <section className="space-y-6 font-sans text-ink">
      <div className="space-y-1.5">
        <h2
          tabIndex={-1}
          className="font-serif text-2xl font-semibold tracking-tight text-ink focus:outline-none sm:text-3xl"
        >
          Tải lên bài giảng âm thanh hoặc video
        </h2>
        <p className="text-sm text-ink-muted sm:text-base">
          Chọn bản ghi bài giảng để hệ thống chuẩn hóa thuật ngữ, tạo phụ đề và
          bản đọc tiếng Việt.
        </p>
      </div>

      {/* PrivacyBanner MUST sit above the upload dropzone */}
      <PrivacyBanner />

      <input
        ref={fileInputRef}
        type="file"
        accept=".mp3,.wav,.m4a,.mp4"
        onChange={handleInputChange}
        className="sr-only"
        aria-label="Chọn tệp bài giảng âm thanh hoặc video"
      />

      {isUploading ? (
        <div className="rounded-2xl border border-primary/30 bg-surface p-6 shadow-xs sm:p-8">
          <div className="flex items-start gap-4">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-primary-soft text-primary">
              <UploadCloud
                className="h-6 w-6"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            </div>
            <div className="min-w-0 flex-1 space-y-3">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <p className="font-medium text-ink wrap-anywhere">
                  Đang tải lên: {uploadingFilename}
                </p>
                <span className="text-sm font-semibold text-primary tabular-nums">
                  {progress.percent}%
                </span>
              </div>

              <div
                role="progressbar"
                aria-label="Tiến độ tải tệp lên"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={progress.percent}
                className="h-2.5 w-full overflow-hidden rounded-full bg-surface-muted"
              >
                <div
                  className="h-full w-full origin-left rounded-full bg-primary transition-transform duration-200"
                  style={{ transform: `scaleX(${progress.percent / 100})` }}
                />
              </div>

              <p
                role="status"
                aria-atomic="true"
                className="text-sm text-ink-muted tabular-nums"
              >
                {formatSizeMb(progress.loaded)} / {formatSizeMb(progress.total)}
              </p>
            </div>
          </div>
        </div>
      ) : uploadedFile ? (
        <div
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={`rounded-2xl border p-6 shadow-xs transition-colors duration-200 sm:p-7 ${
            isDragOver
              ? "border-dashed border-primary bg-primary-soft"
              : "border-verified/30 bg-surface"
          }`}
        >
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex min-w-0 items-start gap-4">
              <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-verified-soft text-verified">
                <FileAudio
                  className="h-6 w-6"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
              </div>
              <div className="min-w-0 space-y-1">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-verified">
                  <CheckCircle2
                    className="h-4 w-4 shrink-0"
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <span>Tệp đã sẵn sàng</span>
                </div>
                <p className="text-base font-semibold text-ink wrap-anywhere">
                  {uploadedFile.filename}
                </p>
                <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-ink-muted tabular-nums">
                  <span>
                    Thời lượng:{" "}
                    <span className="font-medium text-ink">
                      {formatDuration(uploadedFile.duration)}
                    </span>
                  </span>
                  <span aria-hidden="true">·</span>
                  <span>{formatSizeMb(uploadedFile.sizeBytes)}</span>
                </p>
              </div>
            </div>

            <button
              type="button"
              onClick={handleOpenPicker}
              className="inline-flex min-h-[44px] shrink-0 cursor-pointer items-center justify-center gap-2 rounded-xl border border-border bg-surface-muted px-4 py-2 text-sm font-medium text-ink transition-colors duration-200 hover:border-primary/40 hover:bg-primary-soft hover:text-primary"
            >
              <RefreshCw
                className="h-4 w-4 shrink-0"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span>Đổi tệp khác</span>
            </button>
          </div>
        </div>
      ) : (
        <div
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-5 py-10 text-center transition-colors duration-200 sm:px-8 sm:py-12 ${
            isDragOver
              ? "border-primary bg-primary-soft"
              : "border-border bg-surface hover:border-primary/40 hover:bg-surface-muted/40"
          }`}
        >
          <div
            className={`mb-4 flex h-14 w-14 items-center justify-center rounded-2xl transition-colors duration-200 ${
              isDragOver
                ? "bg-primary text-white"
                : "bg-primary-soft text-primary"
            }`}
          >
            <UploadCloud
              className="h-7 w-7"
              strokeWidth={1.75}
              aria-hidden="true"
            />
          </div>

          <p className="text-base font-medium text-ink">
            {isDragOver
              ? "Thả tệp vào đây để bắt đầu tải lên"
              : "Kéo thả tệp bài giảng vào đây"}
          </p>
          <p className="mt-1 text-sm text-ink-muted">
            hoặc chọn tệp trực tiếp từ máy tính của bạn
          </p>

          <button
            type="button"
            onClick={handleOpenPicker}
            className="mt-5 inline-flex min-h-[44px] cursor-pointer items-center justify-center gap-2 rounded-xl border border-primary/30 bg-surface px-5 py-2.5 text-sm font-semibold text-primary shadow-xs transition-colors duration-200 hover:bg-primary-soft"
          >
            <FileAudio
              className="h-4 w-4 shrink-0"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span>Chọn tệp từ máy tính</span>
          </button>

          <p className="mt-4 text-xs text-ink-muted tabular-nums sm:text-sm">
            Hỗ trợ .mp3, .wav, .m4a, .mp4 · Tối đa 500 MB · tối đa 120 phút
          </p>
        </div>
      )}

      {uploadError && (
        <ErrorAlert
          error={uploadError}
          onRetry={lastFileRef.current ? handleRetry : undefined}
        />
      )}

      <div className="flex flex-col-reverse gap-3 border-t border-border pt-5 sm:flex-row sm:items-center sm:justify-end">
        <button
          type="button"
          onClick={onNext}
          disabled={uploadedFile === null || isUploading}
          className="inline-flex min-h-[44px] w-full cursor-pointer items-center justify-center gap-2 rounded-xl bg-primary px-6 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors duration-200 hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
        >
          <span>Tiếp tục chọn chủ đề</span>
          <ArrowRight
            className="h-4 w-4 shrink-0"
            strokeWidth={1.75}
            aria-hidden="true"
          />
        </button>
      </div>
    </section>
  );
}
