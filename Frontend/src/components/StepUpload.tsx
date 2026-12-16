import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, DragEvent, KeyboardEvent, MouseEvent, RefObject } from "react";
import {
  ArrowLeftRight,
  ArrowRight,
  CheckCircle2,
  FileAudio,
  FolderOpen,
  Loader2,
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

  const handleDropzoneClick = (event: MouseEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest("button")) {
      return;
    }
    triggerFilePicker();
  };

  const handleDropzoneKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.target !== event.currentTarget) {
      return;
    }
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      triggerFilePicker();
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
    <section
      className="flex flex-col gap-6 font-sans"
      aria-labelledby="step-upload-title"
    >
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

      {/* Main Stitch Upload Card */}
      <div className="flex flex-col gap-5 rounded-xl border border-card-border bg-card-surface p-6">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 space-y-1">
            <h1
              id="step-upload-title"
              ref={headingRef}
              tabIndex={-1}
              className="text-[18px] leading-[26px] font-semibold tracking-tight text-on-surface outline-none sm:text-[20px]"
            >
              Tải tệp bài giảng
            </h1>
            <p className="text-xs leading-relaxed text-on-surface-variant sm:text-[13px]">
              Chọn hoặc kéo thả bản ghi âm thanh hoặc video bài giảng để bắt đầu
              tách lời và chuẩn hóa thuật ngữ.
            </p>
          </div>
          <span className="shrink-0 rounded-md border border-card-border bg-surface-elevated px-2.5 py-1 font-mono text-xs font-medium text-on-surface-variant">
            Local Whisper
          </span>
        </header>

        {/* Dashed Dropzone */}
        <div
          data-dropzone="true"
          tabIndex={isUploading ? -1 : 0}
          aria-label="Kéo thả tệp bài giảng hoặc nhấn Enter để chọn tệp từ máy"
          onClick={handleDropzoneClick}
          onKeyDown={handleDropzoneKeyDown}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={`flex flex-col items-center justify-between gap-4 rounded-xl border-2 border-dashed px-6 py-8 transition-colors duration-150 sm:flex-row ${
            isUploading
              ? "cursor-wait border-amber-border bg-surface opacity-70"
              : isDragOver
                ? "cursor-pointer border-primary bg-amber-tint/50"
                : "cursor-pointer border-outline bg-surface hover:border-primary"
          }`}
        >
          <div className="flex items-center gap-4">
            <div
              className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border transition-colors ${
                isDragOver
                  ? "border-primary bg-primary text-on-primary"
                  : "border-amber-border bg-amber-tint text-primary"
              }`}
            >
              <UploadCloud className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="flex flex-col gap-1">
              <span className="text-sm font-semibold text-on-surface">
                {isDragOver
                  ? "Thả tệp bài giảng vào đây"
                  : "Kéo thả tệp vào đây hoặc chọn từ máy tính"}
              </span>
              <span className="text-xs text-on-surface-variant tabular-nums">
                Hỗ trợ{" "}
                <span className="font-mono text-on-surface/90">
                  .mp3, .wav, .m4a, .mp4
                </span>{" "}
                · Tối đa 500 MB · Không giới hạn thời lượng
              </span>
            </div>
          </div>

          <button
            type="button"
            disabled={isUploading}
            onClick={(e) => {
              e.stopPropagation();
              triggerFilePicker();
            }}
            className="inline-flex min-h-[40px] shrink-0 items-center justify-center gap-2 rounded-lg border border-card-border bg-surface-elevated px-4 py-2 text-[13px] font-medium text-on-surface transition-colors duration-150 hover:border-outline disabled:cursor-not-allowed disabled:opacity-50"
          >
            <FolderOpen className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>
              Chọn tệp<span className="sr-only"> từ máy tính</span>
            </span>
          </button>
        </div>

        {/* Active Upload Progress Bar */}
        {isUploading ? (
          <div className="flex flex-col gap-3 rounded-lg border border-amber-border bg-surface p-4">
            <div className="flex items-center justify-between gap-3">
              <div className="flex min-w-0 items-center gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-amber-border bg-amber-tint text-primary">
                  <Loader2
                    className="h-4 w-4 motion-safe:animate-spin"
                    aria-hidden="true"
                  />
                </div>
                <div className="min-w-0">
                  <p className="text-sm font-semibold text-on-surface">
                    Đang tải tệp bài giảng lên máy chủ…
                  </p>
                  <p className="text-xs text-on-surface-variant wrap-anywhere">
                    {uploadingName}
                  </p>
                </div>
              </div>
              <span className="shrink-0 font-mono text-sm font-bold text-primary tabular-nums">
                {progress.percent}%
              </span>
            </div>

            <div className="flex items-center gap-3">
              <div
                role="progressbar"
                aria-label="Tiến độ tải tệp lên"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={progress.percent}
                className="h-2 flex-1 overflow-hidden rounded-full bg-surface-elevated"
              >
                <div
                  className="h-full w-full origin-left rounded-full bg-primary transition-transform duration-300 ease-out"
                  style={{
                    transform: `scaleX(${Math.max(0, Math.min(100, progress.percent)) / 100})`,
                  }}
                />
              </div>
              <span className="shrink-0 font-mono text-xs text-on-surface-variant tabular-nums">
                {formatMegabytes(progress.loaded)} /{" "}
                {formatMegabytes(progress.total)} MB
              </span>
            </div>
          </div>
        ) : uploadedFile ? (
          /* Active Uploaded File Confirmation Bar */
          <div className="flex flex-col gap-3 rounded-lg border border-card-border bg-surface p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex min-w-0 items-center gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-amber-border bg-amber-tint text-on-amber-tint">
                  <FileAudio className="h-4 w-4" aria-hidden="true" />
                </div>
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <span className="text-sm font-semibold text-on-surface wrap-anywhere">
                    {uploadedFile.filename}
                  </span>
                  <span className="inline-flex shrink-0 items-center rounded-sm border border-card-border bg-surface-elevated px-2 py-0.5 font-mono text-xs text-on-surface-variant tabular-nums">
                    {formatDuration(uploadedFile.duration)}
                  </span>
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-sm border border-secondary-blue-border bg-secondary-blue-soft px-2 py-0.5 text-xs font-medium text-secondary-blue">
                    <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Đã tải tệp sẵn sàng</span>
                  </span>
                </div>
              </div>

              <button
                type="button"
                onClick={triggerFilePicker}
                className="inline-flex min-h-[36px] shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[13px] font-medium text-on-surface-variant transition-colors duration-150 hover:bg-surface-elevated hover:text-on-surface"
              >
                <ArrowLeftRight className="h-4 w-4" aria-hidden="true" />
                <span>
                  Đổi tệp<span className="sr-only"> khác</span>
                </span>
              </button>
            </div>

            {/* Sleek 100% Amber Progress Bar */}
            <div className="flex items-center gap-3">
              <div
                className="h-2 flex-1 overflow-hidden rounded-full bg-surface-elevated"
                aria-hidden="true"
              >
                <div className="h-full w-full rounded-full bg-primary" />
              </div>
              <span className="shrink-0 font-mono text-xs text-on-surface-variant tabular-nums">
                {formatMegabytes(uploadedFile.sizeBytes)} /{" "}
                {formatMegabytes(uploadedFile.sizeBytes)} MB
              </span>
            </div>
          </div>
        ) : null}
      </div>

      {error && (
        <ErrorAlert
          message_vi={error.message_vi}
          hint_vi={error.hint_vi}
          autoFocus
          onRetry={lastFileRef.current ? retryLastFile : undefined}
        />
      )}

      {/* Bottom Action Bar */}
      <footer className="flex items-center justify-end border-t border-card-border pt-4">
        <button
          type="button"
          onClick={onNext}
          disabled={!canContinue}
          className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg bg-primary px-6 py-2.5 text-sm font-semibold text-on-primary transition-colors duration-150 hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-45"
        >
          <span>Tiếp tục chọn chủ đề</span>
          <ArrowRight className="h-4 w-4" aria-hidden="true" />
        </button>
      </footer>
    </section>
  );
}
