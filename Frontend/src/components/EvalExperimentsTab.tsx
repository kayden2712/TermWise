import {
  Fragment,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
} from "react";
import {
  ChevronDown,
  ChevronRight,
  FileJson,
  FileSpreadsheet,
  Loader2,
  Upload,
} from "lucide-react";
import { ApiClientError, toApiClientError } from "../api/client";
import type {
  ApiClient,
  ExperimentResultsPayload,
  ExperimentRunSummary,
  ExperimentSummaryRow,
} from "../api/types";
import {
  buildExperimentsCsv,
  parseUploadedExperimentJson,
  SUMMARY_CSV_COLUMNS,
  triggerTextDownload,
} from "../utils/evalExport";
import { ErrorAlert } from "./ErrorAlert";
import {
  readFileAsText,
  TimingStatusBadge,
  timingStatusFromError,
} from "./EvalSingleTab";

export interface EvalExperimentsTabProps {
  api: ApiClient;
}

type SummaryColumn = (typeof SUMMARY_CSV_COLUMNS)[number];

function isFiniteNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

const COLUMN_META: Record<
  SummaryColumn,
  { label: string; direction?: "min" | "max"; format: (row: ExperimentSummaryRow) => string }
> = {
  config: {
    label: "Cấu hình",
    format: (r) => (typeof r.config === "string" && r.config ? r.config : "—"),
  },
  num_items: {
    label: "Số mẫu",
    format: (r) => (isFiniteNum(r.num_items) ? String(r.num_items) : "—"),
  },
  wer: {
    label: "WER",
    direction: "min",
    format: (r) => (isFiniteNum(r.wer) ? `${(r.wer * 100).toFixed(2)}%` : "—"),
  },
  term_wrong: {
    label: "Thuật ngữ sai",
    direction: "min",
    format: (r) => (isFiniteNum(r.term_wrong) ? String(r.term_wrong) : "—"),
  },
  term_precision: {
    label: "Precision",
    direction: "max",
    format: (r) =>
      isFiniteNum(r.term_precision)
        ? `${(r.term_precision * 100).toFixed(1)}%`
        : "—",
  },
  term_recall: {
    label: "Recall",
    direction: "max",
    format: (r) =>
      isFiniteNum(r.term_recall) ? `${(r.term_recall * 100).toFixed(1)}%` : "—",
  },
  term_f1: {
    label: "F1",
    direction: "max",
    format: (r) =>
      isFiniteNum(r.term_f1) ? `${(r.term_f1 * 100).toFixed(1)}%` : "—",
  },
  timing_error_s: {
    label: "Độ lệch L3",
    direction: "min",
    format: (r) =>
      isFiniteNum(r.timing_error_s) ? `${r.timing_error_s.toFixed(2)}s` : "—",
  },
  rouge1: {
    label: "ROUGE-1",
    direction: "max",
    format: (r) =>
      isFiniteNum(r.rouge1) ? `${(r.rouge1 * 100).toFixed(1)}%` : "—",
  },
  rougeL: {
    label: "ROUGE-L",
    direction: "max",
    format: (r) =>
      isFiniteNum(r.rougeL) ? `${(r.rougeL * 100).toFixed(1)}%` : "—",
  },
  rtf_total: {
    label: "RTF tổng",
    direction: "min",
    format: (r) => (isFiniteNum(r.rtf_total) ? r.rtf_total.toFixed(3) : "—"),
  },
  rtf_asr_raw: {
    label: "RTF ASR",
    direction: "min",
    format: (r) =>
      isFiniteNum(r.rtf_asr_raw) ? r.rtf_asr_raw.toFixed(3) : "—",
  },
  estimated_cost_usd: {
    label: "Chi phí (USD)",
    direction: "min",
    format: (r) =>
      isFiniteNum(r.estimated_cost_usd)
        ? `$${r.estimated_cost_usd.toFixed(4)}`
        : "—",
  },
};

function computeBestValues(
  rows: ExperimentSummaryRow[]
): Partial<Record<SummaryColumn, number>> {
  if (rows.length === 0) return {};
  const best: Partial<Record<SummaryColumn, number>> = {};
  for (const col of SUMMARY_CSV_COLUMNS) {
    const dir = COLUMN_META[col].direction;
    if (!dir) continue;
    const values = rows.map((r) => r[col]).filter(isFiniteNum);
    if (values.length === 0) continue;
    best[col] = dir === "min" ? Math.min(...values) : Math.max(...values);
  }
  return best;
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

export function EvalExperimentsTab({ api }: EvalExperimentsTabProps) {
  const [runs, setRuns] = useState<ExperimentRunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [payload, setPayload] = useState<ExperimentResultsPayload | null>(null);
  const [uploadedName, setUploadedName] = useState<string | null>(null);
  const [expandedConfigs, setExpandedConfigs] = useState<Record<string, boolean>>({});
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<ApiClientError | null>(null);
  const requestControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!api.listExperiments) return;
    requestControllerRef.current?.abort();
    const controller = new AbortController();
    requestControllerRef.current = controller;
    let active = true;

    const loadInitial = async () => {
      setIsLoading(true);
      setError(null);
      try {
        const listRes = await api.listExperiments!(controller.signal);
        if (!active || controller.signal.aborted) return;
        setRuns(listRes.runs);

        if (listRes.runs.length > 0 && api.getExperimentRun) {
          const firstId = listRes.runs[0].run_id;
          setSelectedRunId(firstId);
          const runData = await api.getExperimentRun(firstId, controller.signal);
          if (!active || controller.signal.aborted) return;
          setPayload(runData);
          setUploadedName(null);
        }
      } catch (err) {
        if (!active || controller.signal.aborted || isAbortError(err)) return;
        setError(toApiClientError(err));
      } finally {
        if (active && !controller.signal.aborted) {
          setIsLoading(false);
        }
      }
    };

    void loadInitial();
    return () => {
      active = false;
      controller.abort();
      requestControllerRef.current?.abort();
    };
  }, [api]);

  const handleSelectRun = async (runId: string) => {
    setSelectedRunId(runId);
    setExpandedConfigs({});
    if (!runId || !api.getExperimentRun) return;

    requestControllerRef.current?.abort();
    const controller = new AbortController();
    requestControllerRef.current = controller;

    setIsLoading(true);
    setError(null);
    try {
      const data = await api.getExperimentRun(runId, controller.signal);
      if (controller.signal.aborted) return;
      setPayload(data);
      setUploadedName(null);
    } catch (err) {
      if (!isAbortError(err) && !controller.signal.aborted) {
        setError(toApiClientError(err));
      }
    } finally {
      if (!controller.signal.aborted) {
        setIsLoading(false);
      }
    }
  };

  const handleUploadResultsJson = async (e: ChangeEvent<HTMLInputElement>) => {
    const input = e.target;
    const file = input.files?.[0];
    if (!file) return;

    requestControllerRef.current?.abort();
    requestControllerRef.current = null;
    setIsLoading(false);
    setSelectedRunId("");
    setError(null);
    try {
      const raw = await readFileAsText(file);
      const parsed = parseUploadedExperimentJson(raw);
      setPayload(parsed);
      setUploadedName(file.name);
      setExpandedConfigs({});
    } catch (err) {
      const message =
        err instanceof Error
          ? err.message
          : "Không thể đọc tệp results.json.";
      setError(
        new ApiClientError(
          message,
          "Hãy chọn tệp JSON kết quả thực nghiệm có trường 'metadata' và 'summary_rows'.",
          400
        )
      );
    } finally {
      input.value = "";
    }
  };

  const toggleExpand = (config: string) => {
    setExpandedConfigs((prev) => ({ ...prev, [config]: !prev[config] }));
  };

  const summaryRows = useMemo(
    () => (Array.isArray(payload?.summary_rows) ? payload.summary_rows : []),
    [payload]
  );

  const bestValues = useMemo(
    () => computeBestValues(summaryRows),
    [summaryRows]
  );

  const handleExportJson = () => {
    if (!payload) return;
    const baseName = uploadedName?.replace(/\.json$/i, "") || selectedRunId || "experiments";
    triggerTextDownload(
      `${baseName}.json`,
      JSON.stringify(payload, null, 2),
      "application/json;charset=utf-8"
    );
  };

  const handleExportCsv = () => {
    if (!payload) return;
    const baseName = uploadedName?.replace(/\.json$/i, "") || selectedRunId || "experiments";
    triggerTextDownload(
      `${baseName}.csv`,
      buildExperimentsCsv(payload),
      "text/csv;charset=utf-8"
    );
  };

  const meta = payload?.metadata;

  return (
    <div className="flex flex-col gap-6">
      {/* Controls bar */}
      <section
        aria-label="Chọn dữ liệu thực nghiệm C0–C5"
        className="flex flex-wrap items-end justify-between gap-4 rounded-xl border border-card-border bg-card-surface p-5"
      >
        <div className="flex flex-wrap items-end gap-4">
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="experiment-run-select"
              className="text-xs font-medium text-on-surface-variant"
            >
              Chọn lần chạy thực nghiệm
            </label>
            <select
              id="experiment-run-select"
              aria-label="Chọn lần chạy thực nghiệm"
              value={selectedRunId}
              disabled={runs.length === 0 || isLoading}
              onChange={(e) => {
                void handleSelectRun(e.target.value);
              }}
              className="min-h-[40px] min-w-[240px] rounded-lg border border-card-border bg-surface px-3 py-2 text-sm text-on-surface focus:border-primary focus:outline-none disabled:opacity-60"
            >
              {runs.length === 0 ? (
                <option value="">Chưa có lần chạy trên máy chủ</option>
              ) : (
                <>
                  <option value="">
                    {uploadedName
                      ? `Tệp cục bộ: ${uploadedName}`
                      : "— Chọn lần chạy trên máy chủ —"}
                  </option>
                  {runs.map((run) => (
                    <option key={run.run_id} value={run.run_id}>
                      {run.run_id}
                      {run.split ? ` (${run.split})` : ""}
                    </option>
                  ))}
                </>
              )}
            </select>
          </div>

          <label className="inline-flex min-h-[40px] cursor-pointer items-center gap-2 rounded-lg border border-card-border bg-surface-elevated px-3.5 py-2 text-xs font-medium text-on-surface transition-colors hover:border-amber-border hover:bg-amber-tint">
            <Upload className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>Tải tệp results.json</span>
            <input
              type="file"
              accept=".json"
              aria-label="Tải tệp results.json"
              className="sr-only"
              onChange={(e) => {
                void handleUploadResultsJson(e);
              }}
            />
          </label>

          {uploadedName && (
            <span className="rounded-md border border-amber-border bg-amber-tint px-2.5 py-1 text-xs font-medium text-on-amber-tint">
              Tệp cục bộ: {uploadedName}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={!payload}
            onClick={handleExportJson}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-card-border bg-surface-elevated px-3.5 py-2 text-xs font-medium text-on-surface transition-colors hover:border-amber-border hover:bg-amber-tint disabled:cursor-not-allowed disabled:opacity-50"
          >
            <FileJson className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>Xuất JSON</span>
          </button>
          <button
            type="button"
            disabled={!payload}
            onClick={handleExportCsv}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-card-border bg-surface-elevated px-3.5 py-2 text-xs font-medium text-on-surface transition-colors hover:border-amber-border hover:bg-amber-tint disabled:cursor-not-allowed disabled:opacity-50"
          >
            <FileSpreadsheet className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>Xuất CSV</span>
          </button>
        </div>
      </section>

      {error && (
        <ErrorAlert
          message_vi={error.message_vi}
          hint_vi={error.hint_vi}
          autoFocus
        />
      )}

      {isLoading && (
        <div
          role="status"
          className="flex items-center justify-center gap-2 rounded-xl border border-card-border bg-card-surface p-8 text-sm text-on-surface-variant"
        >
          <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden="true" />
          <span>Đang tải kết quả thực nghiệm...</span>
        </div>
      )}

      {!isLoading && !payload && !error && (
        <div className="rounded-xl border border-card-border bg-card-surface p-8 text-center text-sm text-on-surface-variant">
          Chưa có dữ liệu thực nghiệm. Hãy chọn một lần chạy hoặc tải lên tệp <span className="font-mono text-on-surface">results.json</span>.
        </div>
      )}

      {payload && (
        <>
          {/* Metadata strip */}
          <section
            aria-label="Thông tin lần chạy thực nghiệm"
            className="grid grid-cols-2 gap-4 rounded-xl border border-card-border bg-card-surface p-4 sm:grid-cols-3 lg:grid-cols-6"
          >
            <div>
              <p className="text-xs text-on-surface-variant">Tập dữ liệu (split)</p>
              <p className="font-mono text-sm font-semibold text-on-surface">
                {meta?.split ?? "—"}
              </p>
            </div>
            <div>
              <p className="text-xs text-on-surface-variant">Số bài giảng</p>
              <p className="font-mono text-sm font-semibold text-on-surface tabular-nums">
                {meta?.num_items ?? "—"}
              </p>
            </div>
            <div>
              <p className="text-xs text-on-surface-variant">Mô hình ASR</p>
              <p className="font-mono text-sm font-semibold text-on-surface">
                {meta?.models?.asr_model ?? "—"}
              </p>
            </div>
            <div>
              <p className="text-xs text-on-surface-variant">Mô hình LLM</p>
              <p className="font-mono text-sm font-semibold text-on-surface">
                {meta?.models?.llm_model ?? "—"}
              </p>
            </div>
            <div>
              <p className="text-xs text-on-surface-variant">Tổng chi phí (USD)</p>
              <p className="font-mono text-sm font-semibold text-primary tabular-nums">
                {isFiniteNum(meta?.total_estimated_cost_usd)
                  ? `$${meta.total_estimated_cost_usd.toFixed(4)}`
                  : "—"}
              </p>
            </div>
            <div className="col-span-2 sm:col-span-3 lg:col-span-1">
              <p className="text-xs text-on-surface-variant">Ghi chú C5</p>
              <p className="text-xs text-on-surface wrap-anywhere">
                {meta?.c5_note ?? "—"}
              </p>
            </div>
          </section>

          {/* C0-C5 comparison table */}
          <section className="overflow-hidden rounded-xl border border-card-border bg-card-surface">
            <div className="overflow-x-auto">
              <table
                aria-label="Bảng so sánh C0–C5"
                className="w-full border-collapse text-left text-sm"
              >
                <thead>
                  <tr className="border-b border-card-border bg-surface text-xs uppercase text-on-surface-variant">
                    <th className="px-3 py-3 font-semibold" scope="col">
                      Chi tiết
                    </th>
                    {SUMMARY_CSV_COLUMNS.map((col) => (
                      <th
                        key={col}
                        scope="col"
                        className="whitespace-nowrap px-3 py-3 font-semibold"
                      >
                        {COLUMN_META[col].label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-card-border tabular-nums">
                  {summaryRows.map((row) => {
                    const isExpanded = Boolean(expandedConfigs[row.config]);
                    const itemRows = Array.isArray(payload?.items?.[row.config])
                      ? payload.items[row.config]
                      : [];

                    return (
                      <Fragment key={row.config}>
                        <tr className="hover:bg-surface-elevated/50">
                          <td className="px-3 py-2.5">
                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              aria-label={`Xem chi tiết ${row.config}`}
                              onClick={() => toggleExpand(row.config)}
                              className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-card-border bg-surface text-on-surface-variant hover:border-amber-border hover:text-primary"
                            >
                              {isExpanded ? (
                                <ChevronDown className="h-4 w-4" aria-hidden="true" />
                              ) : (
                                <ChevronRight className="h-4 w-4" aria-hidden="true" />
                              )}
                            </button>
                          </td>

                          {SUMMARY_CSV_COLUMNS.map((col) => {
                            const bestVal = bestValues[col];
                            const isBest =
                              bestVal !== undefined && row[col] === bestVal;
                            const formatted = COLUMN_META[col].format(row);

                            return (
                              <td
                                key={col}
                                data-best={isBest ? "true" : undefined}
                                className={`whitespace-nowrap px-3 py-2.5 font-mono text-xs ${
                                  col === "config"
                                    ? "font-semibold text-on-surface"
                                    : isBest
                                      ? "bg-amber-tint/70 font-bold text-primary"
                                      : "text-on-surface"
                                }`}
                              >
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span>{formatted}</span>
                                  {col === "timing_error_s" &&
                                    isFiniteNum(row.timing_error_s) && (
                                      <TimingStatusBadge
                                        status={timingStatusFromError(
                                          row.timing_error_s
                                        )}
                                      />
                                    )}
                                </div>
                              </td>
                            );
                          })}
                        </tr>

                        {isExpanded && (
                          <tr className="bg-surface/80">
                            <td
                              colSpan={SUMMARY_CSV_COLUMNS.length + 1}
                              className="px-5 py-4"
                            >
                              {itemRows.length === 0 ? (
                                <p className="text-xs text-on-surface-variant">
                                  Không có dữ liệu chi tiết theo từng bài giảng cho cấu hình {row.config}.
                                </p>
                              ) : (
                                <div className="overflow-x-auto rounded-lg border border-card-border">
                                  <table className="w-full border-collapse text-left text-xs">
                                    <thead>
                                      <tr className="border-b border-card-border bg-card-surface text-on-surface-variant">
                                        <th className="px-3 py-2 font-semibold">Mẫu</th>
                                        <th className="px-3 py-2 font-semibold">Lĩnh vực</th>
                                        <th className="px-3 py-2 font-semibold">Chủ đề</th>
                                        <th className="px-3 py-2 font-semibold">Thời lượng</th>
                                        <th className="px-3 py-2 font-semibold">WER</th>
                                        <th className="px-3 py-2 font-semibold">Sai</th>
                                        <th className="px-3 py-2 font-semibold">F1</th>
                                        <th className="px-3 py-2 font-semibold">Lệch L3</th>
                                        <th className="px-3 py-2 font-semibold">ROUGE-L</th>
                                        <th className="px-3 py-2 font-semibold">RTF</th>
                                        <th className="px-3 py-2 font-semibold">Chi phí</th>
                                      </tr>
                                    </thead>
                                    <tbody className="divide-y divide-card-border tabular-nums">
                                      {itemRows.map((item, idx) => (
                                        <tr key={item.id ?? idx}>
                                          <td className="px-3 py-2 font-mono font-medium text-on-surface">
                                            {item.id ?? "—"}
                                          </td>
                                          <td className="px-3 py-2 text-on-surface-variant">
                                            {item.domain ?? "—"}
                                          </td>
                                          <td className="px-3 py-2 text-on-surface">
                                            {item.topic ?? "—"}
                                          </td>
                                          <td className="px-3 py-2 font-mono">
                                            {isFiniteNum(item.duration_s)
                                              ? `${item.duration_s.toFixed(1)}s`
                                              : "—"}
                                          </td>
                                          <td className="px-3 py-2 font-mono">
                                            {isFiniteNum(item.wer)
                                              ? `${(item.wer * 100).toFixed(2)}%`
                                              : "—"}
                                          </td>
                                          <td className="px-3 py-2 font-mono">
                                            {isFiniteNum(item.term_wrong)
                                              ? item.term_wrong
                                              : "—"}
                                          </td>
                                          <td className="px-3 py-2 font-mono text-primary">
                                            {isFiniteNum(item.term_f1)
                                              ? `${(item.term_f1 * 100).toFixed(1)}%`
                                              : "—"}
                                          </td>
                                          <td className="px-3 py-2 font-mono">
                                            {isFiniteNum(item.timing_error_s)
                                              ? `${item.timing_error_s.toFixed(2)}s`
                                              : "—"}
                                          </td>
                                          <td className="px-3 py-2 font-mono">
                                            {isFiniteNum(item.rougeL)
                                              ? `${(item.rougeL * 100).toFixed(1)}%`
                                              : "—"}
                                          </td>
                                          <td className="px-3 py-2 font-mono">
                                            {isFiniteNum(item.rtf_total)
                                              ? item.rtf_total.toFixed(3)
                                              : "—"}
                                          </td>
                                          <td className="px-3 py-2 font-mono">
                                            {isFiniteNum(item.estimated_cost_usd)
                                              ? `$${item.estimated_cost_usd.toFixed(4)}`
                                              : "—"}
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              )}
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
