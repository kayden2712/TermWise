import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Evaluation } from "../pages/Evaluation";
import { ApiClientError, createApiClient } from "../api/client";
import type {
  ApiClient,
  EvalScoreResponse,
  ExperimentResultsPayload,
  ExperimentsListResponse,
} from "../api/types";

function makeMockApi(overrides: Partial<ApiClient> = {}): ApiClient {
  const base = createApiClient({ baseUrl: "/api" });
  return {
    ...base,
    scoreEvaluation: vi.fn(),
    listExperiments: vi.fn().mockResolvedValue({ runs: [] }),
    getExperimentRun: vi.fn(),
    ...overrides,
  };
}

function makePartialScoreResponse(
  overrides: Partial<EvalScoreResponse> = {}
): EvalScoreResponse {
  return {
    wer: 0.085,
    terms: {
      mode: "count",
      overall: {
        wrong: 2,
        precision: 0.9,
        recall: 0.85,
        f1: 0.874,
        tp: 17,
        fp: 2,
        fn: 3,
      },
      system: {
        wrong: 1,
        precision: 0.95,
        recall: 0.9,
        f1: 0.924,
        tp: 9,
        fp: 0,
        fn: 1,
      },
      hidden: {
        wrong: 1,
        precision: 0.85,
        recall: 0.8,
        f1: 0.824,
        tp: 8,
        fp: 2,
        fn: 2,
      },
      missing_terms: [
        {
          term: "Backpropagation",
          expected: 2,
          actual: 1,
          split: "system",
          found_variants: ["bách pro"],
        },
      ],
      extra_terms: [
        {
          term: "Overfitting",
          expected: 0,
          actual: 1,
          split: "hidden",
        },
      ],
    },
    timing: {
      avg_error_s: 0.14,
      max_error_s: 0.68,
      within_0_2s_ratio: 0.8,
      within_0_5s_ratio: 0.9,
      num_segments: 10,
      status: "good",
      segments: [
        {
          index: 1,
          ref_start: 0,
          ref_end: 4.0,
          hyp_start: 0.1,
          hyp_end: 4.1,
          drift_s: 0.1,
          status: "good",
          ref_text: "Câu chuẩn một",
          hyp_text: "Câu đầu ra một",
        },
        {
          index: 4,
          ref_start: 12.0,
          ref_end: 16.5,
          hyp_start: 12.68,
          hyp_end: 17.18,
          drift_s: 0.68,
          status: "fail",
          ref_text: "Đoạn lệch nhiều",
          hyp_text: "Đoạn bị trễ",
        },
      ],
    },
    summary: null,
    label_warnings: [
      "Danh sách thuật ngữ L4 có 10 mục (chuẩn khuyến nghị 20–40 thuật ngữ).",
    ],
    meta: {
      source: "session",
      session_id: "sess-eval-1",
      evaluated_at: "2026-12-16T14:00:00+00:00",
    },
    ...overrides,
  };
}

function makeExperimentsPayload(): ExperimentResultsPayload {
  return {
    metadata: {
      split: "test",
      num_items: 5,
      configs: ["C0", "C5"],
      models: {
        asr_backend: "faster-whisper",
        asr_model: "large-v3",
        llm_model: "gpt-4o-mini",
      },
      c5_note: "Pipeline đầy đủ + chuẩn hóa thuật ngữ ngữ cảnh",
      total_estimated_cost_usd: 0.045,
    },
    summary_rows: [
      {
        config: "C0",
        num_items: 5,
        wer: 0.21,
        term_wrong: 9,
        term_precision: 0.72,
        term_recall: 0.68,
        term_f1: 0.699,
        timing_error_s: 0.55,
        rouge1: 0.51,
        rougeL: 0.44,
        rtf_total: 0.22,
        rtf_asr_raw: 0.18,
        estimated_cost_usd: 0.0,
      },
      {
        config: "C5",
        num_items: 5,
        wer: 0.09,
        term_wrong: 2,
        term_precision: 0.94,
        term_recall: 0.91,
        term_f1: 0.925,
        timing_error_s: 0.16,
        rouge1: 0.74,
        rougeL: 0.68,
        rtf_total: 0.35,
        rtf_asr_raw: 0.19,
        estimated_cost_usd: 0.045,
      },
    ],
    items: {
      C0: [
        {
          id: "lec-01",
          domain: "ml",
          topic: "Mạng nơ-ron",
          duration_s: 120,
          glossary_term_count: 15,
          glossary_sources: ["builtin"],
          wer: 0.21,
          term_wrong: 9,
          term_precision: 0.72,
          term_recall: 0.68,
          term_f1: 0.699,
          timing_error_s: 0.55,
          rouge1: 0.51,
          rougeL: 0.44,
          rtf: { total: 0.22 },
          rtf_total: 0.22,
          rtf_asr_raw: 0.18,
          estimated_cost_usd: 0.0,
          warnings: [],
        },
      ],
      C5: [
        {
          id: "lec-01",
          domain: "ml",
          topic: "Mạng nơ-ron",
          duration_s: 120,
          glossary_term_count: 15,
          glossary_sources: ["builtin", "user"],
          wer: 0.09,
          term_wrong: 2,
          term_precision: 0.94,
          term_recall: 0.91,
          term_f1: 0.925,
          timing_error_s: 0.16,
          rouge1: 0.74,
          rougeL: 0.68,
          rtf: { total: 0.35 },
          rtf_total: 0.35,
          rtf_asr_raw: 0.19,
          estimated_cost_usd: 0.045,
          warnings: ["Nhắc nhẹ"],
        },
      ],
    },
  };
}

describe("Evaluation Page (Task 5)", () => {
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:eval-mock");
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
    vi.restoreAllMocks();
  });

  it("renders 2 accessible tabs and prefills initialSessionId and initialFilename", () => {
    const api = makeMockApi();
    render(
      <Evaluation
        api={api}
        initialSessionId="sess-from-review"
        initialFilename="Bai_giang_01.mp4"
      />
    );

    const tablist = screen.getByRole("tablist", { name: "Chế độ đánh giá" });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs).toHaveLength(2);
    expect(tabs[0]).toHaveTextContent("Chấm trực tiếp");
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(tabs[0]).toHaveAttribute("tabindex", "0");
    expect(tabs[1]).toHaveTextContent("So sánh C0–C5");
    expect(tabs[1]).toHaveAttribute("aria-selected", "false");
    expect(tabs[1]).toHaveAttribute("tabindex", "-1");

    // Keyboard navigation (ArrowRight, ArrowLeft, End, Home)
    tabs[0].focus();
    fireEvent.keyDown(tabs[0], { key: "ArrowRight" });
    expect(tabs[1]).toHaveAttribute("aria-selected", "true");
    expect(tabs[1]).toHaveAttribute("tabindex", "0");
    expect(tabs[0]).toHaveAttribute("tabindex", "-1");
    expect(document.activeElement).toBe(tabs[1]);

    fireEvent.keyDown(tabs[1], { key: "ArrowLeft" });
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(document.activeElement).toBe(tabs[0]);

    fireEvent.keyDown(tabs[0], { key: "End" });
    expect(tabs[1]).toHaveAttribute("aria-selected", "true");
    expect(document.activeElement).toBe(tabs[1]);

    fireEvent.keyDown(tabs[1], { key: "Home" });
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(document.activeElement).toBe(tabs[0]);

    const sessionInput = screen.getByLabelText(/Mã phiên/i) as HTMLInputElement;
    expect(sessionInput.value).toBe("sess-from-review");
    expect(screen.getByText("Bai_giang_01.mp4")).toBeInTheDocument();
  });

  it("submits scoreEvaluation with partial labels, renders 4 KPI cards, L3 badges, L4 breakdown, details, and label_warnings", async () => {
    const user = userEvent.setup();
    const scoreEvaluation = vi
      .fn()
      .mockResolvedValueOnce(makePartialScoreResponse())
      .mockResolvedValueOnce(
        makePartialScoreResponse({
          timing: {
            avg_error_s: 0.32,
            max_error_s: 0.48,
            within_0_2s_ratio: 0.4,
            within_0_5s_ratio: 1,
            num_segments: 5,
            status: "pass",
            segments: [],
          },
        })
      )
      .mockResolvedValueOnce(
        makePartialScoreResponse({
          timing: {
            avg_error_s: 0.72,
            max_error_s: 1.1,
            within_0_2s_ratio: 0.1,
            within_0_5s_ratio: 0.4,
            num_segments: 5,
            status: "fail",
            segments: [],
          },
        })
      );
    const api = makeMockApi({ scoreEvaluation });

    render(
      <Evaluation
        api={api}
        initialSessionId="sess-eval-1"
        initialFilename="lecture.mp4"
      />
    );

    await user.type(
      screen.getByLabelText(/Văn bản chuẩn/i, { selector: "textarea" }),
      "Hôm nay học Backpropagation."
    );
    await user.type(
      screen.getByLabelText(/L3 — Mốc thời gian chuẩn/i, { selector: "textarea" }),
      "1\n00:00:00,000 --> 00:00:04,000\nCâu chuẩn một"
    );
    await user.type(
      screen.getByLabelText(/L4 — Thuật ngữ chuyên ngành/i, { selector: "textarea" }),
      "term,variants,domain,split\nBackpropagation,bách pro,ml,system"
    );

    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));

    await waitFor(() => {
      expect(scoreEvaluation).toHaveBeenCalledTimes(1);
    });
    expect(scoreEvaluation).toHaveBeenCalledWith(
      expect.objectContaining({
        session_id: "sess-eval-1",
        ref_text: "Hôm nay học Backpropagation.",
        ref_subtitle: "1\n00:00:00,000 --> 00:00:04,000\nCâu chuẩn một",
        ref_terms_csv:
          "term,variants,domain,split\nBackpropagation,bách pro,ml,system",
      })
    );

    expect(screen.getByText("8.50%")).toBeInTheDocument();
    expect(screen.getByText("Chưa có nhãn")).toBeInTheDocument();
    expect(screen.getByText("Đạt mục tiêu (< 0,2s)")).toBeInTheDocument();

    expect(screen.getByText("Tổng thể")).toBeInTheDocument();
    expect(screen.getByText("Hệ thống (50%)")).toBeInTheDocument();
    expect(screen.getByText("Test ẩn (50%)")).toBeInTheDocument();

    expect(screen.getByText("Backpropagation")).toBeInTheDocument();
    expect(screen.getByText("bách pro")).toBeInTheDocument();
    expect(screen.getByText("Overfitting")).toBeInTheDocument();

    expect(screen.getByText("Đoạn lệch nhiều")).toBeInTheDocument();
    expect(screen.getByText("Đoạn bị trễ")).toBeInTheDocument();
    expect(screen.queryByText("Câu chuẩn một")).not.toBeInTheDocument();

    expect(
      screen.getByText(/Danh sách thuật ngữ L4 có 10 mục/i)
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));
    await waitFor(() => {
      expect(screen.getByText("Đạt ngưỡng phụ đề (< 0,5s)")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));
    await waitFor(() => {
      expect(screen.getByText("Vượt ngưỡng (>= 0,5s)")).toBeInTheDocument();
    });
  });

  it("supports Export JSON and Export CSV buttons cleanly and renders L5 TOC matches + error states", async () => {
    const user = userEvent.setup();
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    const scoreEvaluation = vi
      .fn()
      .mockResolvedValueOnce(
        makePartialScoreResponse({
          summary: {
            overall_rouge: { rouge1: 0.72, rougeL: 0.65 },
            toc: {
              ref_count: 1,
              hyp_count: 1,
              avg_time_error_s: 1.5,
              title_rouge1: 0.8,
              title_rougeL: 0.75,
              matches: [
                {
                  ref_index: 0,
                  hyp_index: 0,
                  ref_start: 10,
                  hyp_start: 11.5,
                  time_error_s: 1.5,
                  ref_title: "Giới thiệu CNN",
                  hyp_title: "Mở đầu CNN",
                  title_rouge1: 0.8,
                  title_rougeL: 0.75,
                },
              ],
            },
          },
        })
      )
      .mockRejectedValueOnce(
        new ApiClientError(
          "Không tìm thấy phiên đánh giá.",
          "Vui lòng kiểm tra lại mã phiên.",
          404
        )
      );

    const api = makeMockApi({ scoreEvaluation });
    render(<Evaluation api={api} />);

    // Manual mode file upload + scoring
    const hypFileInput = screen.getByLabelText(/Tải tệp đầu ra/i);
    const hypFile = new File(["Nội dung bài giảng CNN"], "output.txt", {
      type: "text/plain",
    });
    fireEvent.change(hypFileInput, { target: { files: [hypFile] } });

    await waitFor(() => {
      expect(
        (screen.getByLabelText(/Văn bản hoặc phụ đề đầu ra/i) as HTMLTextAreaElement)
          .value
      ).toBe("Nội dung bài giảng CNN");
    });

    await user.type(
      screen.getByLabelText(/L5 — Tóm tắt toàn bài/i, { selector: "textarea" }),
      "Tóm tắt chuẩn"
    );
    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));

    await waitFor(() => {
      expect(screen.getByText("Giới thiệu CNN")).toBeInTheDocument();
    });
    expect(screen.getByText("Mở đầu CNN")).toBeInTheDocument();

    const exportJsonBtn = screen.getByRole("button", { name: /Xuất JSON/i });
    const exportCsvBtn = screen.getByRole("button", { name: /Xuất CSV/i });
    await user.click(exportJsonBtn);
    await user.click(exportCsvBtn);

    expect(URL.createObjectURL).toHaveBeenCalledTimes(2);
    expect(clickSpy).toHaveBeenCalledTimes(2);
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);

    // Second call triggers API error
    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));
    await waitFor(() => {
      expect(
        screen.getByText("Không tìm thấy phiên đánh giá.")
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText("Vui lòng kiểm tra lại mã phiên.")
    ).toBeInTheDocument();
  });

  it("switches to So sánh C0–C5 tab, loads experiments, highlights best values, expands per-item rows, and parses uploaded results.json", async () => {
    const user = userEvent.setup();
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    const listExperiments = vi.fn().mockResolvedValue({
      runs: [
        {
          run_id: "run-2026-12-16",
          created_at: "2026-12-16T12:00:00Z",
          split: "test",
          num_items: 5,
          configs: ["C0", "C5"],
        },
        {
          run_id: "run-2026-12-15",
          created_at: "2026-12-15T12:00:00Z",
          split: "dev",
          num_items: 3,
          configs: ["C0", "C5"],
        },
      ],
    } satisfies ExperimentsListResponse);

    const payload1 = makeExperimentsPayload();
    const payload2: ExperimentResultsPayload = {
      ...makeExperimentsPayload(),
      metadata: {
        split: "dev",
        num_items: 3,
        models: { asr_model: "medium", llm_model: "gpt-4o" },
      },
    };

    const getExperimentRun = vi
      .fn()
      .mockResolvedValueOnce(payload1)
      .mockResolvedValueOnce(payload2);

    const api = makeMockApi({ listExperiments, getExperimentRun });
    render(<Evaluation api={api} />);

    await user.click(screen.getByRole("tab", { name: /So sánh C0–C5/i }));

    await waitFor(() => {
      expect(listExperiments).toHaveBeenCalledTimes(1);
      expect(getExperimentRun).toHaveBeenCalledWith(
        "run-2026-12-16",
        expect.anything()
      );
    });

    expect(screen.getByText("large-v3")).toBeInTheDocument();
    expect(screen.getByText("gpt-4o-mini")).toBeInTheDocument();
    expect(
      screen.getByText(/Pipeline đầy đủ \+ chuẩn hóa thuật ngữ ngữ cảnh/i)
    ).toBeInTheDocument();

    const table = screen.getByRole("table", { name: /Bảng so sánh C0–C5/i });
    const c5Row = within(table).getByText("C5").closest("tr")!;
    const c0Row = within(table).getByText("C0").closest("tr")!;

    expect(c5Row.querySelectorAll('[data-best="true"]').length).toBeGreaterThanOrEqual(7);
    expect(c0Row.querySelectorAll('[data-best="true"]').length).toBeGreaterThanOrEqual(2);
    expect(within(c5Row).getByText("Đạt mục tiêu (< 0,2s)")).toBeInTheDocument();
    expect(within(c0Row).getByText("Vượt ngưỡng (>= 0,5s)")).toBeInTheDocument();

    // Expand drill-down on C5
    await user.click(within(c5Row).getByRole("button", { name: /Xem chi tiết C5/i }));
    await waitFor(() => {
      expect(screen.getByText("lec-01")).toBeInTheDocument();
    });
    expect(screen.getByText("Mạng nơ-ron")).toBeInTheDocument();

    // Export JSON & CSV on experiments tab
    await user.click(screen.getByRole("button", { name: /Xuất JSON/i }));
    await user.click(screen.getByRole("button", { name: /Xuất CSV/i }));
    expect(clickSpy).toHaveBeenCalledTimes(2);

    // Select second run
    await user.selectOptions(
      screen.getByLabelText(/Chọn lần chạy thực nghiệm/i),
      "run-2026-12-15"
    );
    await waitFor(() => {
      expect(getExperimentRun).toHaveBeenCalledWith(
        "run-2026-12-15",
        expect.anything()
      );
    });
    expect(screen.getByText("medium")).toBeInTheDocument();

    // Upload valid local results.json
    const uploadedPayload: ExperimentResultsPayload = {
      ...makeExperimentsPayload(),
      metadata: {
        split: "uploaded-custom",
        num_items: 2,
        models: { asr_model: "custom-asr", llm_model: "custom-llm" },
      },
    };
    const fileInput = screen.getByLabelText(/Tải tệp results\.json/i);
    const validFile = new File([JSON.stringify(uploadedPayload)], "results.json", {
      type: "application/json",
    });
    fireEvent.change(fileInput, { target: { files: [validFile] } });

    await waitFor(() => {
      expect(screen.getByText("custom-asr")).toBeInTheDocument();
    });

    // Upload invalid JSON -> displays Vietnamese error
    const invalidFile = new File(["{invalid"], "bad.json", {
      type: "application/json",
    });
    fireEvent.change(fileInput, { target: { files: [invalidFile] } });

    await waitFor(() => {
      expect(
        screen.getByText(/Tệp JSON kết quả thực nghiệm không hợp lệ/i)
      ).toBeInTheDocument();
    });
  });

  it("validates invalid TOC JSON locally and sends hyp_subtitle for .srt uploads", async () => {
    const user = userEvent.setup();
    const scoreEvaluation = vi.fn().mockResolvedValue(
      makePartialScoreResponse({
        summary: null,
        terms: null,
        wer: null,
        timing: null,
      })
    );
    const api = makeMockApi({ scoreEvaluation });
    render(<Evaluation api={api} />);

    const srtContent = "1\n00:00:00,000 --> 00:00:02,000\nXin chào";
    const srtFile = new File([srtContent], "hyp.srt", { type: "text/plain" });
    fireEvent.change(screen.getByLabelText(/Tải tệp đầu ra/i), {
      target: { files: [srtFile] },
    });

    await waitFor(() => {
      expect(
        (screen.getByLabelText(/Văn bản hoặc phụ đề đầu ra/i, {
          selector: "textarea",
        }) as HTMLTextAreaElement).value
      ).toBe(srtContent);
    });

    const refTocBox = screen.getByLabelText(/L5 — Mục lục chuẩn/i, {
      selector: "textarea",
    });
    fireEvent.change(refTocBox, { target: { value: "{not-valid" } });
    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));

    expect(
      screen.getByText(/L5 — Mục lục chuẩn không đúng định dạng JSON/i)
    ).toBeInTheDocument();
    expect(scoreEvaluation).not.toHaveBeenCalled();

    await user.clear(refTocBox);
    fireEvent.change(refTocBox, {
      target: { value: '[{"start": 0, "title": "Mở đầu"}]' },
    });
    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));

    await waitFor(() => {
      expect(scoreEvaluation).toHaveBeenCalledWith(
        expect.objectContaining({
          hyp_subtitle: srtContent,
          ref_toc: [{ start: 0, title: "Mở đầu" }],
        })
      );
    });
  });

  it("handles file read errors cleanly in UploadTextareaField without unhandled rejection", async () => {
    const api = makeMockApi();
    render(<Evaluation api={api} />);

    const badFile = new File(["abc"], "broken.txt", { type: "text/plain" });
    Object.defineProperty(badFile, "text", {
      value: vi.fn().mockRejectedValue(new Error("Lỗi đọc tệp bị hỏng")),
    });

    fireEvent.change(screen.getByLabelText(/Tải tệp đầu ra/i), {
      target: { files: [badFile] },
    });

    await waitFor(() => {
      expect(screen.getByText("Lỗi đọc tệp bị hỏng")).toBeInTheDocument();
    });
  });

  it("clears selectedRunId on local results.json upload so server runs can be re-selected, and aborts in-flight run fetches", async () => {
    const user = userEvent.setup();
    const listExperiments = vi.fn().mockResolvedValue({
      runs: [
        {
          run_id: "run-1",
          created_at: "2026-12-16T12:00:00Z",
          split: "test",
          num_items: 2,
          configs: ["C0", "C5"],
        },
      ],
    } satisfies ExperimentsListResponse);

    const serverPayload = makeExperimentsPayload();
    const inFlightHolder: {
      resolve?: (value: ExperimentResultsPayload) => void;
    } = {};
    let inFlightSignal: AbortSignal | undefined;

    const getExperimentRun = vi
      .fn()
      .mockImplementationOnce((_id: string, signal?: AbortSignal) => {
        inFlightSignal = signal;
        return new Promise<ExperimentResultsPayload>((resolve) => {
          inFlightHolder.resolve = resolve;
        });
      })
      .mockResolvedValueOnce(serverPayload);

    const api = makeMockApi({ listExperiments, getExperimentRun });
    render(<Evaluation api={api} />);

    await user.click(screen.getByRole("tab", { name: /So sánh C0–C5/i }));
    await waitFor(() => {
      expect(getExperimentRun).toHaveBeenCalledTimes(1);
    });

    const localPayload: ExperimentResultsPayload = {
      ...makeExperimentsPayload(),
      metadata: {
        split: "local-only",
        num_items: 1,
        models: { asr_model: "local-asr", llm_model: "local-llm" },
      },
    };
    const localFile = new File([JSON.stringify(localPayload)], "results.json", {
      type: "application/json",
    });

    fireEvent.change(screen.getByLabelText(/Tải tệp results\.json/i), {
      target: { files: [localFile] },
    });

    await waitFor(() => {
      expect(screen.getByText("local-asr")).toBeInTheDocument();
    });

    expect(inFlightSignal?.aborted).toBe(true);
    const select = screen.getByLabelText(
      /Chọn lần chạy thực nghiệm/i
    ) as HTMLSelectElement;
    expect(select.value).toBe("");

    // Late resolution of aborted server request must NOT overwrite uploaded local payload
    inFlightHolder.resolve?.(serverPayload);
    await Promise.resolve();
    expect(screen.getByText("local-asr")).toBeInTheDocument();

    // Re-selecting the previous server run_id triggers getExperimentRun again
    await user.selectOptions(select, "run-1");
    await waitFor(() => {
      expect(getExperimentRun).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByText("large-v3")).toBeInTheDocument();
  });

  it("routes .srt/.vtt in refText cleanly and clears hypFilename on manual edit", async () => {
    const user = userEvent.setup();
    const scoreEvaluation = vi.fn().mockResolvedValue(
      makePartialScoreResponse({
        summary: null,
        terms: null,
        timing: null,
      })
    );
    const api = makeMockApi({ scoreEvaluation });
    render(<Evaluation api={api} />);

    // 1) Upload hyp.srt then manually edit to plain prose -> must send hyp_text (not hyp_subtitle)
    const hypFile = new File(
      ["1\n00:00:00,000 --> 00:00:02,000\nBản nháp"],
      "hyp.srt",
      { type: "text/plain" }
    );
    fireEvent.change(screen.getByLabelText(/Tải tệp đầu ra/i), {
      target: { files: [hypFile] },
    });
    const hypBox = screen.getByLabelText(/Văn bản hoặc phụ đề đầu ra/i, {
      selector: "textarea",
    });
    await waitFor(() => {
      expect((hypBox as HTMLTextAreaElement).value).toContain("Bản nháp");
    });

    fireEvent.change(hypBox, {
      target: { value: "Văn bản đầu ra thuần túy đã chỉnh sửa" },
    });

    // 2) Upload ref.vtt into refText without refSubtitle -> sends ref_subtitle + ref_text: null
    const vttContent =
      "WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\n<i>Xin chào</i> các bạn";
    const refFile = new File([vttContent], "ref.vtt", { type: "text/vtt" });
    fireEvent.change(screen.getByLabelText(/Tải tệp văn bản chuẩn/i), {
      target: { files: [refFile] },
    });
    const refBox = screen.getByLabelText(/Văn bản chuẩn/i, {
      selector: "textarea",
    });
    await waitFor(() => {
      expect((refBox as HTMLTextAreaElement).value).toBe(vttContent);
    });

    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));
    await waitFor(() => {
      expect(scoreEvaluation).toHaveBeenCalledTimes(1);
    });
    expect(scoreEvaluation).toHaveBeenLastCalledWith(
      expect.objectContaining({
        hyp_text: "Văn bản đầu ra thuần túy đã chỉnh sửa",
        ref_text: null,
        ref_subtitle: vttContent,
      })
    );
    expect(scoreEvaluation.mock.calls[0][0].hyp_subtitle).toBeUndefined();

    // 3) When refSubtitle is ALSO provided separately, refText subtitle syntax is stripped to plain ref_text
    const sepSub = "1\n00:00:00,000 --> 00:00:04,000\nMốc chuẩn riêng";
    fireEvent.change(
      screen.getByLabelText(/L3 — Mốc thời gian chuẩn/i, {
        selector: "textarea",
      }),
      { target: { value: sepSub } }
    );

    await user.click(screen.getByRole("button", { name: /Chấm điểm/i }));
    await waitFor(() => {
      expect(scoreEvaluation).toHaveBeenCalledTimes(2);
    });
    expect(scoreEvaluation).toHaveBeenLastCalledWith(
      expect.objectContaining({
        ref_text: "Xin chào các bạn",
        ref_subtitle: sepSub,
      })
    );
  });

  it("renders partial server results.json rows with missing columns without throwing", async () => {
    const user = userEvent.setup();
    const listExperiments = vi.fn().mockResolvedValue({
      runs: [
        {
          run_id: "partial-run",
          created_at: "2026-12-16T12:00:00Z",
          split: "dev",
          num_items: 1,
          configs: ["C0"],
        },
      ],
    } satisfies ExperimentsListResponse);

    const partialPayload = {
      metadata: {
        split: "dev",
        num_items: 1,
        configs: ["C0"],
      },
      summary_rows: [{ config: "C0", wer: 0.24 }],
      items: {
        C0: [{ id: "lec-partial" }],
      },
    } as unknown as ExperimentResultsPayload;

    const getExperimentRun = vi.fn().mockResolvedValue(partialPayload);
    const api = makeMockApi({ listExperiments, getExperimentRun });
    render(<Evaluation api={api} />);

    await user.click(screen.getByRole("tab", { name: /So sánh C0–C5/i }));
    const table = await screen.findByRole("table", {
      name: /Bảng so sánh C0–C5/i,
    });
    const c0Row = within(table).getByText("C0").closest("tr")!;
    expect(within(c0Row).getByText("24.00%")).toBeInTheDocument();
    expect(within(c0Row).getAllByText("—").length).toBeGreaterThanOrEqual(10);

    await user.click(within(c0Row).getByRole("button", { name: /Xem chi tiết C0/i }));
    expect(await screen.findByText("lec-partial")).toBeInTheDocument();
  });
});
