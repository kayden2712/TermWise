import { useState, type ChangeEvent } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileJson,
  FileSpreadsheet,
  Loader2,
  Play,
  Upload,
} from "lucide-react";
import { ApiClientError, toApiClientError } from "../api/client";
import type {
  ApiClient,
  EvalScoreRequest,
  EvalScoreResponse,
  EvalTermGroupMetrics,
  EvalTimingStatus,
  EvalTocItemDTO,
} from "../api/types";
import { buildEvalCsv, triggerTextDownload } from "../utils/evalExport";
import { ErrorAlert } from "./ErrorAlert";

export interface EvalSingleTabProps {
  api: ApiClient;
  initialSessionId?: string | null;
  initialFilename?: string | null;
}

type SourceMode = "session" | "manual";

const TIMING_STATUS_CONFIG: Record<
  EvalTimingStatus,
  { label: string; className: string }
> = {
  good: {
    label: "Đạt mục tiêu (< 0,2s)",
    className:
      "border-secondary-blue-border bg-secondary-blue-soft text-secondary-blue",
  },
  pass: {
    label: "Đạt ngưỡng phụ đề (< 0,5s)",
    className: "border-amber-border bg-amber-tint text-on-amber-tint",
  },
  fail: {
    label: "Vượt ngưỡng (>= 0,5s)",
    className: "border-error bg-error-container text-on-error-container",
  },
};

export function timingStatusFromError(avgErrorS: number): EvalTimingStatus {
  if (avgErrorS < 0.2) return "good";
  if (avgErrorS < 0.5) return "pass";
  return "fail";
}

export async function readFileAsText(file: File): Promise<string> {
  if (typeof file.text === "function") {
    return file.text();
  }
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () =>
      resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () =>
      reject(reader.error ?? new Error("Không thể đọc nội dung tệp."));
    reader.readAsText(file);
  });
}

export function TimingStatusBadge({ status }: { status: EvalTimingStatus }) {
  const cfg = TIMING_STATUS_CONFIG[status];
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${cfg.className}`}
    >
      {cfg.label}
    </span>
  );
}

interface UploadTextareaFieldProps {
  id: string;
  label: string;
  uploadLabel: string;
  accept: string;
  value: string;
  onChange: (next: string) => void;
  onFileLoaded?: (filename: string, content: string) => void;
  onFileError?: (err: ApiClientError) => void;
  placeholder?: string;
  helperText?: string;
  rows?: number;
  monospace?: boolean;
}

function UploadTextareaField({
  id,
  label,
  uploadLabel,
  accept,
  value,
  onChange,
  onFileLoaded,
  onFileError,
  placeholder,
  helperText,
  rows = 3,
  monospace = false,
}: UploadTextareaFieldProps) {
  const handleFileChange = async (e: ChangeEvent<HTMLInputElement>) => {
    const input = e.target;
    const file = input.files?.[0];
    if (!file) return;
    try {
      const text = await readFileAsText(file);
      onChange(text);
      onFileLoaded?.(file.name, text);
    } catch (err) {
      const message =
        err instanceof Error && err.message.trim().length > 0
          ? err.message
          : `Không thể đọc tệp "${file.name}".`;
      onFileError?.(
        new ApiClientError(
          message,
          "Hãy kiểm tra lại tệp văn bản UTF-8 hợp lệ và thử tải lại.",
          400
        )
      );
    } finally {
      input.value = "";
    }
  };

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label
          htmlFor={id}
          className="text-sm font-medium text-on-surface"
        >
          {label}
        </label>
        <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-card-border bg-surface-elevated px-2.5 py-1 text-xs font-medium text-on-surface transition-colors hover:border-amber-border hover:bg-amber-tint">
          <Upload className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
          <span>{uploadLabel}</span>
          <input
            type="file"
            accept={accept}
            aria-label={uploadLabel}
            className="sr-only"
            onChange={(e) => {
              void handleFileChange(e);
            }}
          />
        </label>
      </div>
      {helperText && (
        <p className="text-xs text-on-surface-variant">{helperText}</p>
      )}
      <textarea
        id={id}
        rows={rows}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className={`w-full rounded-lg border border-card-border bg-surface px-3 py-2 text-sm text-on-surface placeholder:text-on-surface-variant/60 focus:border-primary focus:outline-none ${
          monospace ? "font-mono text-xs" : ""
        }`}
      />
    </div>
  );
}

function parseTocJsonField(raw: string, fieldLabel: string): EvalTocItemDTO[] | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;

  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    throw new ApiClientError(
      `${fieldLabel} không đúng định dạng JSON.`,
      'Hãy nhập mảng JSON hợp lệ dạng [{"start": 0, "title": "Tên mục"}].',
      400
    );
  }

  if (!Array.isArray(parsed)) {
    throw new ApiClientError(
      `${fieldLabel} phải là một mảng JSON các mục lục.`,
      'Ví dụ: [{"start": 0, "title": "Mở đầu"}].',
      400
    );
  }

  return parsed.map((item, idx) => {
    if (
      item === null ||
      typeof item !== "object" ||
      typeof (item as { start?: unknown }).start !== "number" ||
      !Number.isFinite((item as { start: number }).start) ||
      typeof (item as { title?: unknown }).title !== "string"
    ) {
      throw new ApiClientError(
        `Phần tử thứ ${idx + 1} trong ${fieldLabel} thiếu trường 'start' (số) hoặc 'title' (chuỗi).`,
        'Mỗi mục cần có dạng {"start": 12.5, "title": "Tiêu đề"}.',
        400
      );
    }
    return {
      start: (item as { start: number }).start,
      title: (item as { title: string }).title,
    };
  });
}

function looksLikeSubtitle(text: string, filename: string | null): boolean {
  if (filename && /\.(srt|vtt)$/i.test(filename)) {
    return true;
  }
  return /-->/.test(text) || /^\s*WEBVTT\b/i.test(text);
}

function extractTextFromSubtitle(raw: string): string {
  const normalized = raw.replace(/^\ufeff/, "").replace(/\r\n?/g, "\n").trim();
  if (!normalized) return "";
  const blocks = normalized.split(/\n\s*\n/);
  const parts: string[] = [];
  for (const block of blocks) {
    const lines = block
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line.length > 0);
    if (lines.length === 0) continue;

    const firstUpper = lines[0].toUpperCase();
    if (
      firstUpper === "WEBVTT" ||
      firstUpper.startsWith("WEBVTT ") ||
      firstUpper.startsWith("WEBVTT\t") ||
      firstUpper === "NOTE" ||
      firstUpper.startsWith("NOTE ") ||
      firstUpper.startsWith("STYLE") ||
      firstUpper.startsWith("REGION")
    ) {
      continue;
    }

    const cueLines: string[] = [];
    for (let i = 0; i < lines.length; i += 1) {
      if (lines[i].includes("-->")) continue;
      if (i + 1 < lines.length && lines[i + 1].includes("-->")) continue;
      cueLines.push(lines[i]);
    }

    const cleaned = cueLines
      .join(" ")
      .replace(/<[^>]+>/g, "")
      .replace(/\s+/g, " ")
      .trim();
    if (cleaned) {
      parts.push(cleaned);
    }
  }
  return parts.join(" ");
}

function formatPct(value: number, digits = 1): string {
  return `${(value * 100).toFixed(digits)}%`;
}

function formatSec(value: number): string {
  return `${value.toFixed(2)}s`;
}

export function EvalSingleTab({
  api,
  initialSessionId = null,
  initialFilename = null,
}: EvalSingleTabProps) {
  const [sourceMode, setSourceMode] = useState<SourceMode>(
    initialSessionId ? "session" : "manual"
  );
  const [sessionIdInput, setSessionIdInput] = useState(initialSessionId ?? "");
  const [hypText, setHypText] = useState("");
  const [hypFilename, setHypFilename] = useState<string | null>(null);
  const [hypSummary, setHypSummary] = useState("");
  const [hypTocJson, setHypTocJson] = useState("");

  const [refText, setRefText] = useState("");
  const [refTextFilename, setRefTextFilename] = useState<string | null>(null);
  const [refSubtitle, setRefSubtitle] = useState("");
  const [refTermsCsv, setRefTermsCsv] = useState("");
  const [refSummary, setRefSummary] = useState("");
  const [refTocJson, setRefTocJson] = useState("");

  const [isScoring, setIsScoring] = useState(false);
  const [error, setError] = useState<ApiClientError | null>(null);
  const [report, setReport] = useState<EvalScoreResponse | null>(null);

  const handleScore = async () => {
    if (!api.scoreEvaluation) {
      setError(
        new ApiClientError(
          "Chức năng chấm điểm chưa khả dụng.",
          "Hãy kiểm tra kết nối tới máy chủ đánh giá.",
          0
        )
      );
      return;
    }

    setError(null);

    let payload: EvalScoreRequest;
    try {
      const parsedRefToc = parseTocJsonField(refTocJson, "L5 — Mục lục chuẩn");
      const parsedHypToc =
        sourceMode === "manual"
          ? parseTocJsonField(hypTocJson, "Mục lục đầu ra (hyp_toc)")
          : null;

      let resolvedRefText: string | null = refText.trim() ? refText : null;
      let resolvedRefSubtitle: string | null = refSubtitle.trim()
        ? refSubtitle
        : null;

      if (refText.trim() && looksLikeSubtitle(refText, refTextFilename)) {
        if (!resolvedRefSubtitle) {
          resolvedRefSubtitle = refText;
          resolvedRefText = null;
        } else {
          const stripped = extractTextFromSubtitle(refText);
          resolvedRefText = stripped || null;
        }
      }

      payload = {
        ref_text: resolvedRefText,
        ref_subtitle: resolvedRefSubtitle,
        ref_terms_csv: refTermsCsv.trim() ? refTermsCsv : null,
        ref_summary: refSummary.trim() ? refSummary : null,
        ref_toc: parsedRefToc,
      };

      if (sourceMode === "session") {
        const trimmedSid = sessionIdInput.trim();
        if (!trimmedSid) {
          throw new ApiClientError(
            "Vui lòng nhập mã phiên cần chấm điểm.",
            "Hoặc chuyển sang nguồn 'Tải tệp / Dán văn bản' để chấm trực tiếp.",
            400
          );
        }
        payload.session_id = trimmedSid;
      } else {
        const trimmedHyp = hypText.trim();
        if (trimmedHyp) {
          if (looksLikeSubtitle(hypText, hypFilename)) {
            payload.hyp_subtitle = hypText;
          } else {
            payload.hyp_text = hypText;
          }
        }
        payload.hyp_summary = hypSummary.trim() ? hypSummary : null;
        payload.hyp_toc = parsedHypToc;
      }
    } catch (err) {
      setError(toApiClientError(err));
      return;
    }

    setIsScoring(true);
    try {
      const res = await api.scoreEvaluation(payload);
      setReport(res);
    } catch (err) {
      setError(toApiClientError(err));
    } finally {
      setIsScoring(false);
    }
  };

  const handleExportJson = () => {
    if (!report) return;
    const suffix = report.meta.session_id ?? "manual";
    triggerTextDownload(
      `eval-report-${suffix}.json`,
      JSON.stringify(report, null, 2),
      "application/json;charset=utf-8"
    );
  };

  const handleExportCsv = () => {
    if (!report) return;
    const suffix = report.meta.session_id ?? "manual";
    triggerTextDownload(
      `eval-report-${suffix}.csv`,
      buildEvalCsv(report),
      "text/csv;charset=utf-8"
    );
  };

  const l4Groups: Array<{ label: string; metrics: EvalTermGroupMetrics }> =
    report?.terms
      ? [
          { label: "Tổng thể", metrics: report.terms.overall },
          ...(report.terms.system
            ? [{ label: "Hệ thống (50%)", metrics: report.terms.system }]
            : []),
          ...(report.terms.hidden
            ? [{ label: "Test ẩn (50%)", metrics: report.terms.hidden }]
            : []),
        ]
      : [];

  const failingSegments =
    report?.timing?.segments.filter((seg) => seg.drift_s > 0.5) ?? [];

  return (
    <div className="flex flex-col gap-6">
      {/* Input Grid: Output source + Reference labels */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Source output card */}
        <section
          aria-label="Nguồn dữ liệu đầu ra"
          className="flex flex-col gap-4 rounded-xl border border-card-border bg-card-surface p-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-on-surface">
              1. Đầu ra hệ thống cần chấm
            </h2>
            <div
              role="group"
              aria-label="Chọn nguồn đầu ra"
              className="inline-flex rounded-lg border border-card-border bg-surface p-0.5"
            >
              {(
                [
                  { id: "session", label: "Phiên hiện tại" },
                  { id: "manual", label: "Tải tệp / Dán văn bản" },
                ] as const
              ).map((opt) => {
                const active = sourceMode === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSourceMode(opt.id)}
                    className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                      active
                        ? "bg-amber-tint text-primary border border-amber-border"
                        : "text-on-surface-variant hover:text-on-surface"
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          {sourceMode === "session" ? (
            <div className="flex flex-col gap-3">
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="eval-session-id"
                  className="text-sm font-medium text-on-surface"
                >
                  Mã phiên (session_id)
                </label>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    id="eval-session-id"
                    type="text"
                    value={sessionIdInput}
                    onChange={(e) => setSessionIdInput(e.target.value)}
                    placeholder="Nhập mã phiên đã hoàn tất xử lý..."
                    className="min-w-0 flex-1 rounded-lg border border-card-border bg-surface px-3 py-2 font-mono text-sm text-on-surface placeholder:text-on-surface-variant/60 focus:border-primary focus:outline-none"
                  />
                  {initialFilename && (
                    <span className="inline-flex items-center gap-1.5 rounded-md border border-amber-border bg-amber-tint px-2.5 py-1 text-xs font-medium text-on-amber-tint">
                      <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{initialFilename}</span>
                    </span>
                  )}
                </div>
              </div>
              <p className="text-xs text-on-surface-variant">
                Hệ thống sẽ tự động lấy phụ đề đã chuẩn hóa, tóm tắt và mục lục của phiên này để chấm L2–L5.
              </p>
            </div>
          ) : (
            <div className="flex flex-col gap-4">
              <UploadTextareaField
                id="eval-hyp-text"
                label="Văn bản hoặc phụ đề đầu ra"
                uploadLabel="Tải tệp đầu ra (.srt/.vtt/.txt)"
                accept=".srt,.vtt,.txt"
                value={hypText}
                onChange={(val) => {
                  setHypText(val);
                  setHypFilename(null);
                }}
                onFileLoaded={(name) => setHypFilename(name)}
                onFileError={setError}
                placeholder="Dán văn bản đầu ra hoặc nội dung tệp .srt / .vtt..."
                rows={4}
              />
              {hypFilename && (
                <p className="text-xs text-on-surface-variant">
                  Tệp đã nạp: <span className="font-mono text-on-surface">{hypFilename}</span>
                </p>
              )}

              <UploadTextareaField
                id="eval-hyp-summary"
                label="Tóm tắt đầu ra (tùy chọn, L5)"
                uploadLabel="Tải tệp tóm tắt đầu ra (.txt)"
                accept=".txt"
                value={hypSummary}
                onChange={setHypSummary}
                onFileError={setError}
                placeholder="Dán đoạn tóm tắt do hệ thống sinh ra..."
                rows={2}
              />

              <UploadTextareaField
                id="eval-hyp-toc"
                label="Mục lục đầu ra JSON (tùy chọn, L5)"
                uploadLabel="Tải tệp mục lục đầu ra (.json)"
                accept=".json"
                value={hypTocJson}
                onChange={setHypTocJson}
                onFileError={setError}
                placeholder='[{"start": 0, "title": "Mở đầu"}]'
                rows={2}
                monospace
              />
            </div>
          )}
        </section>

        {/* Reference labels card */}
        <section
          aria-label="Nhãn chuẩn tham chiếu"
          className="flex flex-col gap-4 rounded-xl border border-card-border bg-card-surface p-5"
        >
          <div className="flex flex-col gap-1">
            <h2 className="text-base font-semibold text-on-surface">
              2. Nhãn chuẩn tham chiếu (tùy chọn từng tầng L2–L5)
            </h2>
            <p className="text-xs text-on-surface-variant">
              Chỉ cần cung cấp ít nhất một loại nhãn; các tầng chưa có nhãn sẽ hiển thị &ldquo;Chưa có nhãn&rdquo;.
            </p>
          </div>

          <UploadTextareaField
            id="eval-ref-text"
            label="Văn bản chuẩn (WER / ngữ cảnh L4)"
            uploadLabel="Tải tệp văn bản chuẩn"
            accept=".txt,.srt,.vtt"
            value={refText}
            onChange={(val) => {
              setRefText(val);
              setRefTextFilename(null);
            }}
            onFileLoaded={(name) => setRefTextFilename(name)}
            onFileError={setError}
            placeholder="Dán transcript chuẩn để chấm WER và tần suất thuật ngữ L4..."
            rows={3}
          />

          <UploadTextareaField
            id="eval-ref-subtitle"
            label="L3 — Mốc thời gian chuẩn"
            uploadLabel="Tải tệp phụ đề chuẩn"
            accept=".srt,.vtt,.json"
            value={refSubtitle}
            onChange={setRefSubtitle}
            onFileError={setError}
            placeholder="Dán nội dung .srt / .vtt / .json có mốc thời gian chuẩn..."
            rows={3}
            monospace
          />

          <UploadTextareaField
            id="eval-ref-terms"
            label="L4 — Thuật ngữ chuyên ngành (.csv)"
            uploadLabel="Tải tệp thuật ngữ CSV"
            accept=".csv,.txt"
            value={refTermsCsv}
            onChange={setRefTermsCsv}
            onFileError={setError}
            helperText="Cột hỗ trợ: term,variants,domain,split hoặc Đúng,Biến thể sai,Lĩnh vực,Nhóm"
            placeholder={"term,variants,domain,split\nBackpropagation,bách pro,ml,system"}
            rows={3}
            monospace
          />

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <UploadTextareaField
              id="eval-ref-summary"
              label="L5 — Tóm tắt toàn bài (.txt)"
              uploadLabel="Tải tóm tắt chuẩn"
              accept=".txt"
              value={refSummary}
              onChange={setRefSummary}
              onFileError={setError}
              placeholder="Dán tóm tắt chuẩn..."
              rows={2}
            />

            <UploadTextareaField
              id="eval-ref-toc"
              label="L5 — Mục lục chuẩn (.json)"
              uploadLabel="Tải mục lục chuẩn"
              accept=".json"
              value={refTocJson}
              onChange={setRefTocJson}
              onFileError={setError}
              placeholder='[{"start": 0, "title": "Giới thiệu"}]'
              rows={2}
              monospace
            />
          </div>
        </section>
      </div>

      {/* Action bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-card-border bg-card-surface px-5 py-3.5">
        <button
          type="button"
          disabled={isScoring}
          onClick={() => {
            void handleScore();
          }}
          className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-lg bg-primary px-5 py-2 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-60"
        >
          {isScoring ? (
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <Play className="h-4 w-4" aria-hidden="true" />
          )}
          <span>{isScoring ? "Đang chấm điểm..." : "Chấm điểm"}</span>
        </button>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={!report}
            onClick={handleExportJson}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-card-border bg-surface-elevated px-3.5 py-2 text-xs font-medium text-on-surface transition-colors hover:border-amber-border hover:bg-amber-tint disabled:cursor-not-allowed disabled:opacity-50"
          >
            <FileJson className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>Xuất JSON</span>
          </button>
          <button
            type="button"
            disabled={!report}
            onClick={handleExportCsv}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-card-border bg-surface-elevated px-3.5 py-2 text-xs font-medium text-on-surface transition-colors hover:border-amber-border hover:bg-amber-tint disabled:cursor-not-allowed disabled:opacity-50"
          >
            <FileSpreadsheet className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>Xuất CSV</span>
          </button>
        </div>
      </div>

      {error && (
        <ErrorAlert
          message_vi={error.message_vi}
          hint_vi={error.hint_vi}
          autoFocus
        />
      )}

      {/* Results Dashboard */}
      {report && (
        <div className="flex flex-col gap-6">
          {/* 4 KPI cards */}
          <section aria-label="Tổng quan điểm đánh giá L2–L5">
            <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {/* L2 WER */}
              <div className="flex flex-col gap-1.5 rounded-xl border border-card-border bg-card-surface p-4">
                <dt className="text-xs font-medium text-on-surface-variant">
                  WER (L2)
                </dt>
                <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
                  {report.wer !== null ? formatPct(report.wer, 2) : "Chưa có nhãn"}
                </dd>
              </div>

              {/* L4 Terms */}
              <div className="flex flex-col gap-1.5 rounded-xl border border-card-border bg-card-surface p-4">
                <dt className="text-xs font-medium text-on-surface-variant">
                  Thuật ngữ L4
                </dt>
                <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
                  {report.terms
                    ? `F1 ${formatPct(report.terms.overall.f1, 1)}`
                    : "Chưa có nhãn"}
                </dd>
                {report.terms && (
                  <p className="text-xs text-on-surface-variant tabular-nums">
                    Sai: {report.terms.overall.wrong} ·{" "}
                    {report.terms.mode === "count" ? "Đếm tần suất" : "Có mặt"}
                  </p>
                )}
              </div>

              {/* L3 Timing */}
              <div className="flex flex-col gap-1.5 rounded-xl border border-card-border bg-card-surface p-4">
                <dt className="text-xs font-medium text-on-surface-variant">
                  Độ lệch mốc thời gian L3
                </dt>
                <dd className="flex flex-wrap items-center gap-2 font-mono text-2xl font-bold text-on-surface tabular-nums">
                  {report.timing ? (
                    <>
                      <span>{formatSec(report.timing.avg_error_s)}</span>
                      <TimingStatusBadge status={report.timing.status} />
                    </>
                  ) : (
                    <span>Chưa có nhãn</span>
                  )}
                </dd>
                {report.timing && (
                  <p className="text-xs text-on-surface-variant tabular-nums">
                    Tối đa {formatSec(report.timing.max_error_s)} · ≤0,2s:{" "}
                    {formatPct(report.timing.within_0_2s_ratio, 0)}
                  </p>
                )}
              </div>

              {/* L5 Summary & TOC */}
              <div className="flex flex-col gap-1.5 rounded-xl border border-card-border bg-card-surface p-4">
                <dt className="text-xs font-medium text-on-surface-variant">
                  Tóm tắt &amp; Mục lục L5
                </dt>
                <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
                  {report.summary &&
                  (report.summary.overall_rouge || report.summary.toc) ? (
                    report.summary.overall_rouge ? (
                      `ROUGE-L ${formatPct(report.summary.overall_rouge.rougeL, 1)}`
                    ) : (
                      `TOC ${formatPct(report.summary.toc!.title_rougeL, 1)}`
                    )
                  ) : (
                    "Chưa có nhãn"
                  )}
                </dd>
                {report.summary?.toc && (
                  <p className="text-xs text-on-surface-variant tabular-nums">
                    Lệch mục lục:{" "}
                    {report.summary.toc.avg_time_error_s !== null
                      ? formatSec(report.summary.toc.avg_time_error_s)
                      : "—"}
                  </p>
                )}
              </div>
            </dl>
          </section>

          {/* Label warnings */}
          {report.label_warnings.length > 0 && (
            <section
              aria-label="Cảnh báo chuẩn nhãn"
              className="rounded-xl border border-amber-border bg-amber-tint p-4 text-on-surface"
            >
              <div className="flex items-start gap-3">
                <AlertTriangle
                  className="mt-0.5 h-5 w-5 shrink-0 text-on-amber-tint"
                  aria-hidden="true"
                />
                <div className="min-w-0 flex-1 space-y-1.5">
                  <h3 className="text-sm font-semibold text-on-amber-tint">
                    Cảnh báo chuẩn nhãn đánh giá
                  </h3>
                  <ul className="list-disc space-y-1 pl-4 text-sm text-on-surface">
                    {report.label_warnings.map((warning, idx) => (
                      <li key={`${idx}-${warning}`} className="wrap-anywhere">
                        {warning}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </section>
          )}

          {/* L4 breakdown & error terms */}
          {report.terms && (
            <section
              aria-label="Chi tiết thuật ngữ L4"
              className="flex flex-col gap-4 rounded-xl border border-card-border bg-card-surface p-5"
            >
              <h3 className="text-sm font-semibold text-on-surface">
                Phân tích thuật ngữ chuyên ngành (L4)
              </h3>

              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-card-border text-xs uppercase text-on-surface-variant">
                      <th className="px-3 py-2 font-semibold">Nhóm</th>
                      <th className="px-3 py-2 font-semibold">Precision</th>
                      <th className="px-3 py-2 font-semibold">Recall</th>
                      <th className="px-3 py-2 font-semibold">F1</th>
                      <th className="px-3 py-2 font-semibold">Số lỗi (wrong)</th>
                      <th className="px-3 py-2 font-semibold">TP / FP / FN</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-card-border tabular-nums">
                    {l4Groups.map(({ label, metrics }) => (
                      <tr key={label}>
                        <td className="px-3 py-2 font-medium text-on-surface">
                          {label}
                        </td>
                        <td className="px-3 py-2 font-mono">
                          {formatPct(metrics.precision, 1)}
                        </td>
                        <td className="px-3 py-2 font-mono">
                          {formatPct(metrics.recall, 1)}
                        </td>
                        <td className="px-3 py-2 font-mono font-semibold text-primary">
                          {formatPct(metrics.f1, 1)}
                        </td>
                        <td className="px-3 py-2 font-mono">{metrics.wrong}</td>
                        <td className="px-3 py-2 font-mono text-xs text-on-surface-variant">
                          {metrics.tp} / {metrics.fp} / {metrics.fn}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {(report.terms.missing_terms.length > 0 ||
                report.terms.extra_terms.length > 0) && (
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  {report.terms.missing_terms.length > 0 && (
                    <div className="rounded-lg border border-card-border bg-surface p-3.5">
                      <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-on-surface-variant">
                        Thuật ngữ thiếu / sai ({report.terms.missing_terms.length})
                      </h4>
                      <ul className="divide-y divide-card-border text-sm">
                        {report.terms.missing_terms.map((item) => (
                          <li
                            key={`${item.term}-${item.split ?? "all"}`}
                            className="flex flex-col gap-1 py-2"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-medium text-on-surface">
                                {item.term}
                              </span>
                              <span className="font-mono text-xs text-on-surface-variant tabular-nums">
                                Chuẩn: {item.expected} · Đầu ra: {item.actual}
                              </span>
                            </div>
                            {item.found_variants.length > 0 && (
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-xs text-on-surface-variant">
                                  Biến thể gặp:
                                </span>
                                {item.found_variants.map((variant) => (
                                  <span
                                    key={variant}
                                    className="rounded border border-amber-border bg-amber-tint px-1.5 py-0.5 text-xs text-on-amber-tint"
                                  >
                                    {variant}
                                  </span>
                                ))}
                              </div>
                            )}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {report.terms.extra_terms.length > 0 && (
                    <div className="rounded-lg border border-card-border bg-surface p-3.5">
                      <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-on-surface-variant">
                        Thuật ngữ dư ({report.terms.extra_terms.length})
                      </h4>
                      <ul className="divide-y divide-card-border text-sm">
                        {report.terms.extra_terms.map((item) => (
                          <li
                            key={`${item.term}-${item.split ?? "all"}`}
                            className="flex items-center justify-between gap-2 py-2"
                          >
                            <span className="font-medium text-on-surface">
                              {item.term}
                            </span>
                            <span className="font-mono text-xs text-on-surface-variant tabular-nums">
                              Chuẩn: {item.expected} · Đầu ra: {item.actual}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </section>
          )}

          {/* L3 failing segments */}
          {report.timing && failingSegments.length > 0 && (
            <section
              aria-label="Đoạn phụ đề lệch vượt ngưỡng L3"
              className="flex flex-col gap-3 rounded-xl border border-card-border bg-card-surface p-5"
            >
              <h3 className="text-sm font-semibold text-on-surface">
                Các đoạn lệch mốc thời gian vượt ngưỡng (&gt; 0,5s)
              </h3>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-card-border text-xs uppercase text-on-surface-variant">
                      <th className="px-3 py-2 font-semibold">#</th>
                      <th className="px-3 py-2 font-semibold">Mốc chuẩn</th>
                      <th className="px-3 py-2 font-semibold">Mốc đầu ra</th>
                      <th className="px-3 py-2 font-semibold">Độ lệch</th>
                      <th className="px-3 py-2 font-semibold">Phụ đề chuẩn</th>
                      <th className="px-3 py-2 font-semibold">Phụ đề đầu ra</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-card-border">
                    {failingSegments.map((seg) => (
                      <tr key={seg.index}>
                        <td className="px-3 py-2 font-mono text-xs tabular-nums">
                          {seg.index}
                        </td>
                        <td className="px-3 py-2 font-mono text-xs tabular-nums">
                          {seg.ref_start.toFixed(2)}–{seg.ref_end.toFixed(2)}s
                        </td>
                        <td className="px-3 py-2 font-mono text-xs tabular-nums">
                          {seg.hyp_start.toFixed(2)}–{seg.hyp_end.toFixed(2)}s
                        </td>
                        <td className="px-3 py-2 font-mono text-xs font-semibold text-error tabular-nums">
                          {formatSec(seg.drift_s)}
                        </td>
                        <td className="px-3 py-2 text-xs text-on-surface">
                          {seg.ref_text}
                        </td>
                        <td className="px-3 py-2 text-xs text-on-surface-variant">
                          {seg.hyp_text}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {/* L5 TOC matches */}
          {report.summary?.toc && report.summary.toc.matches.length > 0 && (
            <section
              aria-label="Đối chiếu mục lục L5"
              className="flex flex-col gap-3 rounded-xl border border-card-border bg-card-surface p-5"
            >
              <h3 className="text-sm font-semibold text-on-surface">
                Đối chiếu mục lục (L5)
              </h3>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-card-border text-xs uppercase text-on-surface-variant">
                      <th className="px-3 py-2 font-semibold">Mốc chuẩn</th>
                      <th className="px-3 py-2 font-semibold">Tiêu đề chuẩn</th>
                      <th className="px-3 py-2 font-semibold">Mốc đầu ra</th>
                      <th className="px-3 py-2 font-semibold">Tiêu đề đầu ra</th>
                      <th className="px-3 py-2 font-semibold">Độ lệch</th>
                      <th className="px-3 py-2 font-semibold">ROUGE-L</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-card-border tabular-nums">
                    {report.summary.toc.matches.map((match) => (
                      <tr key={`${match.ref_index}-${match.hyp_index}`}>
                        <td className="px-3 py-2 font-mono text-xs">
                          {formatSec(match.ref_start)}
                        </td>
                        <td className="px-3 py-2 text-xs font-medium text-on-surface">
                          {match.ref_title}
                        </td>
                        <td className="px-3 py-2 font-mono text-xs">
                          {formatSec(match.hyp_start)}
                        </td>
                        <td className="px-3 py-2 text-xs text-on-surface-variant">
                          {match.hyp_title}
                        </td>
                        <td className="px-3 py-2 font-mono text-xs">
                          {formatSec(match.time_error_s)}
                        </td>
                        <td className="px-3 py-2 font-mono text-xs text-primary">
                          {formatPct(match.title_rougeL, 1)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
