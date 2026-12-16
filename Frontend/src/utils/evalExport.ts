import type {
  EvalScoreResponse,
  EvalTermGroupMetrics,
  ExperimentResultsPayload,
  ExperimentSummaryRow,
} from "../api/types";

const UTF8_BOM = "\uFEFF";

export const SUMMARY_CSV_COLUMNS = [
  "config",
  "num_items",
  "wer",
  "term_wrong",
  "term_precision",
  "term_recall",
  "term_f1",
  "timing_error_s",
  "rouge1",
  "rougeL",
  "rtf_total",
  "rtf_asr_raw",
  "estimated_cost_usd",
] as const satisfies readonly (keyof ExperimentSummaryRow)[];

function escapeCsvCell(value: unknown): string {
  if (value === null || value === undefined) {
    return "";
  }
  const text = String(value);
  if (/[,"\n\r]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

function toCsvLine(cells: readonly unknown[]): string {
  return cells.map(escapeCsvCell).join(",");
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Xuất báo cáo đánh giá đơn lẻ L2–L5 sang chuỗi CSV có UTF-8 BOM. */
export function buildEvalCsv(report: EvalScoreResponse): string {
  const rows: unknown[][] = [["level", "metric", "value", "detail"]];

  if (report.wer !== null && report.wer !== undefined) {
    rows.push(["L2", "wer", report.wer, report.meta?.source ?? ""]);
  }

  if (report.terms) {
    const groups: Array<[string, EvalTermGroupMetrics | null]> = [
      ["overall", report.terms.overall],
      ["system", report.terms.system],
      ["hidden", report.terms.hidden],
    ];
    for (const [groupName, group] of groups) {
      if (!group) {
        continue;
      }
      const modeDetail = `mode=${report.terms.mode}`;
      rows.push(["L4", `term_${groupName}_precision`, group.precision, modeDetail]);
      rows.push(["L4", `term_${groupName}_recall`, group.recall, modeDetail]);
      rows.push(["L4", `term_${groupName}_f1`, group.f1, modeDetail]);
      rows.push([
        "L4",
        `term_${groupName}_wrong`,
        group.wrong,
        `tp=${group.tp}; fp=${group.fp}; fn=${group.fn}`,
      ]);
    }
  }

  if (report.timing) {
    rows.push([
      "L3",
      "timing_avg_error_s",
      report.timing.avg_error_s,
      `num_segments=${report.timing.num_segments}`,
    ]);
    rows.push(["L3", "timing_max_error_s", report.timing.max_error_s, ""]);
    rows.push([
      "L3",
      "timing_within_0_2s_ratio",
      report.timing.within_0_2s_ratio,
      "",
    ]);
    rows.push([
      "L3",
      "timing_within_0_5s_ratio",
      report.timing.within_0_5s_ratio,
      "",
    ]);
    rows.push(["L3", "timing_status", report.timing.status, ""]);
  }

  if (report.summary) {
    if (report.summary.overall_rouge) {
      rows.push(["L5", "summary_rouge1", report.summary.overall_rouge.rouge1, ""]);
      rows.push(["L5", "summary_rougeL", report.summary.overall_rouge.rougeL, ""]);
    }
    if (report.summary.toc) {
      rows.push([
        "L5",
        "toc_title_rouge1",
        report.summary.toc.title_rouge1,
        `ref=${report.summary.toc.ref_count}; hyp=${report.summary.toc.hyp_count}`,
      ]);
      rows.push(["L5", "toc_title_rougeL", report.summary.toc.title_rougeL, ""]);
      rows.push([
        "L5",
        "toc_avg_time_error_s",
        report.summary.toc.avg_time_error_s ?? "",
        "",
      ]);
    }
  }

  for (const warning of report.label_warnings ?? []) {
    rows.push(["warning", "label_warning", warning, ""]);
  }

  return UTF8_BOM + rows.map(toCsvLine).join("\n");
}

/** Xuất bảng tổng hợp thực nghiệm C0–C5 sang chuỗi CSV đúng thứ tự cột Backend. */
export function buildExperimentsCsv(payload: ExperimentResultsPayload): string {
  const header = toCsvLine(SUMMARY_CSV_COLUMNS);
  const body = payload.summary_rows.map((row) =>
    toCsvLine(SUMMARY_CSV_COLUMNS.map((col) => row[col]))
  );
  return UTF8_BOM + [header, ...body].join("\n");
}

const REQUIRED_SUMMARY_NUMERIC_FIELDS = SUMMARY_CSV_COLUMNS.slice(1) as ReadonlyArray<
  Exclude<keyof ExperimentSummaryRow, "config">
>;

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** Phân tích và kiểm tra tính hợp lệ của tệp results.json do người dùng tải lên. */
export function parseUploadedExperimentJson(
  raw: string
): ExperimentResultsPayload {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error("Tệp JSON kết quả thực nghiệm không hợp lệ.");
  }

  if (!isPlainObject(parsed)) {
    throw new Error(
      "Dữ liệu JSON phải là đối tượng chứa metadata và summary_rows."
    );
  }

  if (!isPlainObject(parsed.metadata)) {
    throw new Error(
      "Thiếu trường 'metadata' hợp lệ trong tệp kết quả thực nghiệm."
    );
  }

  if (!Array.isArray(parsed.summary_rows) || parsed.summary_rows.length === 0) {
    throw new Error("Trường 'summary_rows' phải là mảng không rỗng.");
  }

  for (const row of parsed.summary_rows) {
    if (
      !isPlainObject(row) ||
      typeof row.config !== "string" ||
      row.config.trim().length === 0
    ) {
      throw new Error(
        "Mỗi dòng trong 'summary_rows' phải là đối tượng có trường 'config'."
      );
    }

    for (const field of REQUIRED_SUMMARY_NUMERIC_FIELDS) {
      if (!isFiniteNumber(row[field])) {
        throw new Error(
          `Dòng '${row.config}' trong 'summary_rows' thiếu hoặc sai giá trị số hợp lệ ở trường '${field}'.`
        );
      }
    }
  }

  if (parsed.items !== undefined) {
    if (!isPlainObject(parsed.items)) {
      throw new Error("Trường 'items' phải là đối tượng ánh xạ theo cấu hình.");
    }
    for (const [configKey, itemList] of Object.entries(parsed.items)) {
      if (!Array.isArray(itemList)) {
        throw new Error(
          `Trường 'items.${configKey}' phải là mảng kết quả theo từng mẫu.`
        );
      }
      for (const item of itemList) {
        if (!isPlainObject(item)) {
          throw new Error(
            `Mỗi phần tử trong 'items.${configKey}' phải là đối tượng JSON.`
          );
        }
      }
    }
  }

  return parsed as unknown as ExperimentResultsPayload;
}

/** Kích hoạt tải xuống tệp văn bản trên trình duyệt và giải phóng Object URL. */
export function triggerTextDownload(
  filename: string,
  content: string,
  mime: string
): void {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";

  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  }
}
