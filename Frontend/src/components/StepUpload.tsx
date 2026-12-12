import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, DragEvent, RefObject } from "react";
import {
  ArrowRight,
  CheckCircle2,
  FileAudio,
  FolderOpen,
  Loader2,
  RefreshCw,
  UploadCloud,
} from "lucide-react";
import { toApiClientError } from "../api/client";
import type { ApiClientError } from "../api/client";
import type { ApiClient, UploadProgressInfo, WizardState } from "../api/types";
import { ErrorAlert } from "./ErrorAlert";
import { PrivacyBanner } from "./PrivacyBanner";

export interface StepUploadProps {
  api: Pick<ApiClient, "createSession" | "uploadAudioFile">;
  sessionId: string | null;
  uploadedFile: WizardState["uploadedFile"];
  onSessionCreated: (sessionId: string) => void;
  onUploaded: (info: {
    filename: string;
    duration: number;
    sizeBytes: number;
  }) => void;
  onNext: () => void;
  headingRef?: RefObject<HTMLHeadingElement | null>;
}

function formatDuration(seconds: number): string {
  const totalSeconds = Math.max(0, Math.round(seconds));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;

  const mm = String(minutes).padStart(2, "0");
  const ss = String(secs).padStart(2, "0");

  if (hours > 0) {
    const hh = String(hours).padStart(2, "0");
    return `${hh}:${mm}:${ss}`;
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

export function StepUpload({
  api,
  sessionId,
  uploadedFile,
  onSessionCreated,
  onUploaded,
  onNext,
  headingRef,
}: StepUploadProps) {
  const [isDragOver, setIsDragOver] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadingName, setUploadingName] = useState("");
  const [progress, setProgress] = useState<UploadProgressInfo>({
    loaded: 0,
    total: 0,
    percent: 0,
  });
  const [error, setError] = useState<ApiClientError | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const lastFileRef = useRef<File | null>(null);
  const activeSessionIdRef = useRef<string | null>(sessionId);
  const prevSessionPropRef = useRef<string | null>(sessionId);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (sessionId !== null) {
      activeSessionIdRef.current = sessionId;
    } else if (prevSessionPropRef.current !== null) {
      activeSessionIdRef.current = null;
    }
    prevSessionPropRef.current = sessionId;
  }, [sessionId]);

  const uploadFile = async (file: File) => {
    if (isUploading) {
      return;
    }

    lastFileRef.current = file;
    setError(null);
    setIsDragOver(false);
    setIsUploading(true);
    setUploadingName(file.name);
    setProgress({ loaded: 0, total: file.size, percent: 0 });

    try {
      let sid = sessionId ?? activeSessionIdRef.current;
      if (!sid) {
        const created = await api.createSession();
        sid = created.session_id;
        activeSessionIdRef.current = sid;
        if (mountedRef.current) {
          onSessionCreated(sid);
        }
      }

      const uploaded = await api.uploadAudioFile(sid, file, (info) => {
        if (mountedRef.current) {
          setProgress(info);
        }
      });

      if (!mountedRef.current) {
        return;
      }

      onUploaded({
        filename: uploaded.filename || file.name,
        duration: uploaded.duration,
        sizeBytes: file.size,
      });
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setError(toApiClientError(err));
    } finally {
      if (mountedRef.current) {
        setIsUploading(false);
      }
    }
  };

  const retryLastFile = () => {
    if (lastFileRef.current) {
      void uploadFile(lastFileRef.current);
    }
  };

  const triggerFilePicker = () => {
    if (!isUploading) {
      fileInputRef.current?.click();
    }
  };

  const handleFileInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const selected = event.target.files?.[0];
    event.target.value = "";
    if (selected) {
      void uploadFile(selected);
    }
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (!isUploading) {
      setIsDragOver(true);
    }
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    const related = event.relatedTarget as Node | null;
    if (!related || !event.currentTarget.contains(related)) {
      setIsDragOver(false);
    }
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragOver(false);
    if (isUploading) {
      return;
    }
    const dropped = event.dataTransfer?.files?.[0];
    if (dropped) {
      void uploadFile(dropped);
    }
  };

  const canContinue = uploadedFile !== null && !isUploading;

  return (
    <section className="space-y-6 font-sans" aria-labelledby="step-upload-title">
      <header className="space-y-1.5">
        <h1
          id="step-upload-title"
          ref={headingRef}
          tabIndex={-1}
          className="font-serif text-2xl font-semibold tracking-tight text-[var(--color-ink)] outline-none sm:text-3xl"
        >
          Tải tệp bài giảng
        </h1>
        <p className="text-sm text-[var(--color-ink-muted)] sm:text-base">
          Chọn bản ghi âm hoặc video bài giảng để bắt đầu nhận dạng và chuẩn hóa
          thuật ngữ chuyên ngành.
        </p>
      </header>

      <PrivacyBanner />

      <input
        ref={fileInputRef}
        type="file"
        accept=".mp3,.wav,.m4a,.mp4"
        disabled={isUploading}
        onChange={handleFileInputChange}
        className="sr-only"
        tabIndex={-1}
        aria-label="Tệp bài giảng âm thanh hoặc video"
      />

      <div
        data-dropzone="true"
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={`rounded-2xl border-2 transition-colors ${
          isUploading
            ? "border-[var(--color-primary)] bg-[var(--color-surface)] p-6 sm:p-8"
            : uploadedFile
              ? isDragOver
                ? "border-dashed border-[var(--color-primary)] bg-[var(--color-primary-soft)] p-6"
                : "border-solid border-teal-200 bg-[var(--color-surface)] p-6"
              : isDragOver
                ? "border-dashed border-[var(--color-primary)] bg-[var(--color-primary-soft)] p-8 text-center sm:p-10"
                : "border-dashed border-[var(--color-border)] bg-[var(--color-surface)] p-8 text-center hover:border-stone-300 sm:p-10"
        }`}
      >
        {isUploading ? (
          <div className="space-y-4">
            <div className="flex items-start gap-3">
              <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[var(--color-primary-soft)] text-[var(--color-primary)]">
                <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
              </div>
              <div className="min-w-0 flex-1">
                <p className="text-sm font-semibold text-[var(--color-ink)]">
                  Đang tải tệp bài giảng lên máy chủ…
                </p>
                <p className="mt-0.5 text-sm text-[var(--color-ink-muted)] wrap-anywhere">
                  {uploadingName}
                </p>
              </div>
              <span className="shrink-0 text-sm font-semibold text-[var(--color-primary)] tabular-nums">
                {progress.percent}%
              </span>
            </div>

            <div
              role="progressbar"
              aria-label="Tiến độ tải tệp lên"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={progress.percent}
              className="h-2.5 w-full overflow-hidden rounded-full bg-[var(--color-surface-muted)]"
            >
              <div
                className="h-full w-full origin-left rounded-full bg-[var(--color-primary)] transition-transform duration-300"
                style={{
                  transform: `scaleX(${Math.max(0, Math.min(100, progress.percent)) / 100})`,
                }}
              />
            </div>

            <div className="flex items-center justify-between text-xs text-[var(--color-ink-muted)] tabular-nums">
              <span>
                {formatMegabytes(progress.loaded)} /{" "}
                {formatMegabytes(progress.total)} MB
              </span>
              <span>Vui lòng giữ tab này mở</span>
            </div>
          </div>
        ) : uploadedFile ? (
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex min-w-0 items-start gap-3.5">
              <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-[var(--color-verified-soft)] text-[var(--color-verified)]">
                <FileAudio className="h-6 w-6" aria-hidden="true" />
              </div>
              <div className="min-w-0 flex-1 space-y-1">
                <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--color-verified)]">
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Đã tải tệp sẵn sàng</span>
                </div>
                <p className="text-base font-semibold text-[var(--color-ink)] wrap-anywhere">
                  {uploadedFile.filename}
                </p>
                <p className="text-sm text-[var(--color-ink-muted)] tabular-nums">
                  <span>{formatDuration(uploadedFile.duration)}</span>
                  <span className="mx-2 text-stone-300" aria-hidden="true">
                    ·
                  </span>
                  <span>{formatMegabytes(uploadedFile.sizeBytes)} MB</span>
                </p>
              </div>
            </div>

            <button
              type="button"
              onClick={triggerFilePicker}
              className="inline-flex min-h-[44px] shrink-0 items-center justify-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-2.5 text-sm font-semibold text-[var(--color-ink)] transition-colors hover:bg-[var(--color-surface-muted)]"
            >
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              <span>Đổi tệp khác</span>
            </button>
          </div>
        ) : (
          <div className="mx-auto flex max-w-md flex-col items-center space-y-4">
            <div
              className={`flex h-14 w-14 items-center justify-center rounded-2xl transition-colors ${
                isDragOver
                  ? "bg-[var(--color-primary)] text-white"
                  : "bg-[var(--color-primary-soft)] text-[var(--color-primary)]"
              }`}
            >
              <UploadCloud className="h-7 w-7" aria-hidden="true" />
            </div>

            <div className="space-y-1">
              <p className="text-base font-semibold text-[var(--color-ink)]">
                {isDragOver
                  ? "Thả tệp bài giảng vào đây"
                  : "Kéo thả tệp bài giảng vào đây"}
              </p>
              <p className="text-sm text-[var(--color-ink-muted)]">
                Hỗ trợ{" "}
                <span className="font-medium text-[var(--color-ink)]">
                  .mp3, .wav, .m4a, .mp4
                </span>
              </p>
              <p className="text-xs text-[var(--color-ink-muted)] tabular-nums">
                Giới hạn tối đa 500 MB · 120 phút
              </p>
            </div>

            <button
              type="button"
              onClick={triggerFilePicker}
              className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl border border-indigo-200 bg-[var(--color-surface)] px-5 py-2.5 text-sm font-semibold text-[var(--color-primary)] shadow-xs transition-colors hover:bg-[var(--color-primary-soft)]"
            >
              <FolderOpen className="h-4 w-4" aria-hidden="true" />
              <span>Chọn tệp từ máy tính</span>
            </button>
          </div>
        )}
      </div>

      {error && (
        <ErrorAlert
          message_vi={error.message_vi}
          hint_vi={error.hint_vi}
          autoFocus
          onRetry={lastFileRef.current ? retryLastFile : undefined}
        />
      )}

      <footer className="flex items-center justify-end border-t border-[var(--color-border)] pt-5">
        <button
          type="button"
          onClick={onNext}
          disabled={!canContinue}
          className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl bg-[var(--color-primary)] px-6 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-[var(--color-primary-hover)] disabled:cursor-not-allowed disabled:opacity-50"
        >
          <span>Tiếp tục chọn chủ đề</span>
          <ArrowRight className="h-4 w-4" aria-hidden="true" />
        </button>
      </footer>
    </section>
  );
}
