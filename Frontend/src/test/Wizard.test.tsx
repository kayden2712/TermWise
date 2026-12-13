import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiClientError } from "../api/client";
import type {
  ApiClient,
  CandidatesResponse,
  DomainsResponse,
  ResultResponse,
  StatusResponse,
} from "../api/types";
import { App } from "../App";
import { Wizard } from "../pages/Wizard";

const SAMPLE_DOMAINS: DomainsResponse = {
  domains: [
    { id: "cntt", name: "Công nghệ thông tin", term_count: 42 },
    { id: "y_hoc", name: "Y học", term_count: 35 },
  ],
};

const SAMPLE_CANDIDATES: CandidatesResponse = {
  candidates: [
    {
      term: {
        term: "GDP",
        variants: ["gi đi pi", "gê đê pê"],
        keep_english: true,
        vi_equivalent: "Tổng sản phẩm quốc nội",
        source: "wiki",
        source_title: "Tổng sản phẩm quốc nội",
        source_page: "https://vi.wikipedia.org/wiki/GDP",
        retrieved_at: "2026-12-12T00:00:00Z",
        score: 0.95,
      },
      evidence: [
        {
          variant: "gi đi pi",
          segment_id: 1,
          sentence: "Hôm nay chúng ta tính gi đi pi danh nghĩa.",
          replaced: "Hôm nay chúng ta tính GDP danh nghĩa.",
          match_count: 2,
        },
      ],
      status: "candidate",
      flags: [],
    },
    {
      term: {
        term: "stagflation",
        variants: ["stắc phờ lây sần", "nhiễu rác"],
        keep_english: true,
        vi_equivalent: "Lạm phát đình trệ",
        source: "asr_raw",
        source_title: null,
        source_page: null,
        retrieved_at: null,
        score: 0.72,
      },
      evidence: [
        {
          variant: "stắc phờ lây sần",
          segment_id: 4,
          sentence: "Hiện tượng stắc phờ lây sần rất khó xử lý.",
          replaced: "Hiện tượng stagflation rất khó xử lý.",
          match_count: 3,
        },
        {
          variant: "stắc phờ lây sần",
          segment_id: 9,
          sentence: "Năm 1970 xảy ra stắc phờ lây sần kéo dài.",
          replaced: "Năm 1970 xảy ra stagflation kéo dài.",
          match_count: 1,
        },
      ],
      status: "unverified",
      flags: ["chưa có nguồn ngoài"],
    },
  ],
  warnings: ["Một số thuật ngữ từ bản ghi thô cần bạn xác nhận thủ công."],
};

const SAMPLE_RESULT: ResultResponse = {
  raw: [{ id: 0, start: 0, end: 5, text: "Hôm nay học gi đi pi.", words: null }],
  processed: [
    { id: 0, start: 0, end: 5, text: "Hôm nay học GDP.", words: null },
  ],
  paragraphs: [{ start: 0, end: 5, text: "Hôm nay học GDP." }],
  replacements: [
    { segment_id: 0, original: "gi đi pi", replaced: "GDP", score: 0.96 },
  ],
  summary: {
    overall: "Bài giảng giới thiệu các chỉ số kinh tế vĩ mô cơ bản.",
    sections: [],
    keywords: ["GDP"],
    questions: [],
    warnings: [],
  },
  warnings: [],
  duration: 185,
  files: ["srt", "vtt", "txt", "docx"],
  rtf: { total: 0.42 },
};

function createMockApi(overrides: Partial<ApiClient> = {}): ApiClient {
  return {
    getDomains: vi.fn().mockResolvedValue(SAMPLE_DOMAINS),
    createSession: vi.fn().mockResolvedValue({ session_id: "sess-123" }),
    uploadAudioFile: vi.fn().mockImplementation(async (_sid, file, onProgress) => {
      onProgress?.({ loaded: file.size, total: file.size, percent: 100 });
      return { duration: 185, filename: file.name };
    }),
    uploadUserTerms: vi.fn().mockResolvedValue({ count: 5 }),
    uploadReferenceDoc: vi.fn().mockResolvedValue({ chars: 1200 }),
    startPrepare: vi
      .fn()
      .mockResolvedValue({ status: "queued", session_id: "sess-123" }),
    getCandidates: vi.fn().mockResolvedValue(SAMPLE_CANDIDATES),
    saveGlossary: vi.fn().mockResolvedValue({
      domain: "Kinh tế vĩ mô",
      saved_count: 2,
      filename: "kinh_te_vi_mo.json",
    }),
    startRun: vi
      .fn()
      .mockResolvedValue({ status: "queued", session_id: "sess-123" }),
    getStatus: vi.fn().mockResolvedValue({
      stage: "hoàn tất",
      progress: 1,
      error: null,
      state: "done",
      job_type: "run",
    } satisfies StatusResponse),
    getResult: vi.fn().mockResolvedValue(SAMPLE_RESULT),
    updateEdits: vi.fn().mockImplementation(async (_sid, body) => ({
      segments: body.segments,
      paragraphs: body.paragraphs,
      updated: true,
    })),
    deleteSession: vi
      .fn()
      .mockResolvedValue({ deleted: true, session_id: "sess-123" }),
    getAudioUrl: vi
      .fn()
      .mockImplementation(
        (sid) => `/api/sessions/${encodeURIComponent(sid)}/audio`
      ),
    getDownloadUrl: vi
      .fn()
      .mockImplementation(
        (sid, fmt) => `/api/sessions/${encodeURIComponent(sid)}/files/${fmt}`
      ),
    ...overrides,
  };
}

async function uploadAndProceedToTopic(user: ReturnType<typeof userEvent.setup>) {
  const file = new File(["audio-bytes"], "bai-giang.mp3", {
    type: "audio/mpeg",
  });
  const fileInput = screen.getByLabelText("Tệp bài giảng âm thanh hoặc video");
  await user.upload(fileInput, file);
  await screen.findByText("Đã tải tệp sẵn sàng");
  await user.click(
    screen.getByRole("button", { name: /Tiếp tục chọn chủ đề/i })
  );
  await screen.findByRole("heading", { name: "Chọn chủ đề & thuật ngữ" });
}

describe("Wizard E2E Integration", () => {
  it("runs fast path when skipping topic: skips /prepare, calls /run with skip=true, and renders 4 download links", async () => {
    const user = userEvent.setup();
    const api = createMockApi();

    render(<Wizard api={api} pollIntervalMs={10} />);

    // Skip-to-main link and brand header visible, End Session hidden before session exists
    expect(
      screen.getByRole("link", { name: "Chuyển đến nội dung chính" })
    ).toHaveAttribute("href", "#main-content");
    expect(screen.getByText("Termwise")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /^Kết thúc phiên$/i })
    ).not.toBeInTheDocument();

    await uploadAndProceedToTopic(user);

    // Header End Session button is now visible
    expect(
      screen.getByRole("button", { name: /^Kết thúc phiên$/i })
    ).toBeInTheDocument();

    // Focus moves to Step 2 heading on route/step change
    const step2Heading = screen.getByRole("heading", {
      name: "Chọn chủ đề & thuật ngữ",
    });
    expect(step2Heading).toHaveFocus();

    // Primary button disabled initially; keep_original checked by default
    const startBtn = screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i });
    expect(startBtn).toBeDisabled();

    const keepOriginalCheckbox = screen.getByRole("checkbox", {
      name: /Giữ nguyên thuật ngữ gốc/i,
    });
    expect(keepOriginalCheckbox).toBeChecked();

    // Select Skip topic
    await user.click(screen.getByRole("radio", { name: /Bỏ qua chủ đề/i }));
    expect(startBtn).toBeEnabled();

    await user.click(startBtn);

    // Must NOT call startPrepare; MUST call startRun with skip: true
    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(api.startPrepare).not.toHaveBeenCalled();
    expect(api.startRun).toHaveBeenCalledTimes(1);
    expect(api.startRun).toHaveBeenCalledWith("sess-123", {
      domain: null,
      skip: true,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });

    // All 4 download links rendered with exact URLs
    const srtLink = screen.getByRole("link", { name: /\.SRT/i });
    const vttLink = screen.getByRole("link", { name: /\.VTT/i });
    const txtLink = screen.getByRole("link", { name: /\.TXT/i });
    const docxLink = screen.getByRole("link", { name: /\.DOCX/i });

    expect(srtLink).toHaveAttribute("href", "/api/sessions/sess-123/files/srt");
    expect(vttLink).toHaveAttribute("href", "/api/sessions/sess-123/files/vtt");
    expect(txtLink).toHaveAttribute("href", "/api/sessions/sess-123/files/txt");
    expect(docxLink).toHaveAttribute(
      "href",
      "/api/sessions/sess-123/files/docx"
    );
  });

  it("runs existing-domain fast path without transcript detection: skips /prepare and sends domain to /run", async () => {
    const user = userEvent.setup();
    const api = createMockApi();

    render(<Wizard api={api} pollIntervalMs={10} />);
    await uploadAndProceedToTopic(user);

    const cnttBtn = await screen.findByRole("button", {
      name: /Công nghệ thông tin/i,
    });
    await user.click(cnttBtn);

    // Transcript detection unchecked by default for existing domain
    expect(
      screen.getByRole("checkbox", {
        name: /Phát hiện thêm thuật ngữ từ chính bản ghi/i,
      })
    ).not.toBeChecked();

    const startBtn = screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i });
    expect(startBtn).toBeEnabled();
    await user.click(startBtn);

    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(api.startPrepare).not.toHaveBeenCalled();
    expect(api.startRun).toHaveBeenCalledWith("sess-123", {
      domain: "cntt",
      skip: false,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });
  });

  it("executes full 5-step new-domain flow with candidate curation, glossary save before /run, onComplete, and session deletion", async () => {
    const user = userEvent.setup();
    const callOrder: string[] = [];
    const onComplete = vi.fn();

    let statusCalls = 0;
    const api = createMockApi({
      getStatus: vi.fn().mockImplementation(async () => {
        statusCalls += 1;
        if (statusCalls === 1) {
          return {
            stage: "tra cứu Wikipedia",
            progress: 0.45,
            error: null,
            state: "running",
            job_type: "prepare",
          } satisfies StatusResponse;
        }
        if (statusCalls === 2) {
          return {
            stage: "hoàn tất",
            progress: 1,
            error: null,
            state: "done",
            job_type: "prepare",
          } satisfies StatusResponse;
        }
        if (statusCalls === 3) {
          return {
            stage: "ASR",
            progress: 0.5,
            error: null,
            state: "running",
            job_type: "run",
          } satisfies StatusResponse;
        }
        return {
          stage: "hoàn tất",
          progress: 1,
          error: null,
          state: "done",
          job_type: "run",
        } satisfies StatusResponse;
      }),
      saveGlossary: vi.fn().mockImplementation(async () => {
        callOrder.push("saveGlossary");
        return {
          domain: "Kinh tế vĩ mô",
          saved_count: 2,
          filename: "kinh_te_vi_mo.json",
        };
      }),
      startRun: vi.fn().mockImplementation(async () => {
        callOrder.push("startRun");
        return { status: "queued", session_id: "sess-123" };
      }),
    });

    render(
      <Wizard api={api} pollIntervalMs={10} onComplete={onComplete} />
    );

    await uploadAndProceedToTopic(user);

    // Choose New Topic and enter "Kinh tế vĩ mô"
    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
    const topicInput = screen.getByLabelText("Tên đề tài");
    await user.type(topicInput, "Kinh tế vĩ mô");

    // Verify transcript detection auto-checked
    expect(
      screen.getByRole("checkbox", {
        name: /Phát hiện thuật ngữ từ chính bản ghi/i,
      })
    ).toBeChecked();

    await user.click(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    );

    // Assert startPrepare payload
    expect(api.startPrepare).toHaveBeenCalledWith("sess-123", {
      topic: "Kinh tế vĩ mô",
      use_wiki: true,
      use_transcript: true,
    });

    // Polls Step 3 until done and transitions to Step 4
    await screen.findByRole("heading", { name: "Duyệt danh sách thuật ngữ" });
    expect(api.getCandidates).toHaveBeenCalledWith(
      "sess-123",
      expect.any(AbortSignal)
    );

    // Verify asr_raw is NOT pre-checked
    const gdpCheckbox = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ GDP",
    });
    const stagflationCheckbox = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ stagflation",
    });
    expect(gdpCheckbox).not.toBeChecked();
    expect(stagflationCheckbox).not.toBeChecked();

    // Verify sentence & replaced inline diff visible for unverified asr_raw
    const diffParagraphs = screen.getAllByText(/Hiện tượng/i);
    expect(diffParagraphs).toHaveLength(2);
    expect(diffParagraphs[0]).toHaveTextContent(
      "Hiện tượng stắc phờ lây sần rất khó xử lý."
    );
    expect(diffParagraphs[1]).toHaveTextContent(
      "Hiện tượng stagflation rất khó xử lý."
    );
    expect(
      screen.getByText("stắc phờ lây sần", { selector: "mark" })
    ).toBeInTheDocument();
    expect(
      screen.getByText("stagflation", { selector: "mark" })
    ).toBeInTheDocument();
    expect(screen.getByText("Khớp 3 đoạn")).toBeInTheDocument();
    expect(screen.getByText("chưa có nguồn ngoài")).toBeInTheDocument();

    // Expand "+1 ví dụ khác"
    await user.click(screen.getByRole("button", { name: /\+1 ví dụ khác/i }));
    const expandedParagraphs = screen.getAllByText(/Năm 1970 xảy ra/i);
    expect(expandedParagraphs).toHaveLength(2);
    expect(expandedParagraphs[0]).toHaveTextContent(
      "Năm 1970 xảy ra stắc phờ lây sần kéo dài."
    );
    expect(expandedParagraphs[1]).toHaveTextContent(
      "Năm 1970 xảy ra stagflation kéo dài."
    );

    // Filter to Wikipedia and click "Chọn tất cả Wikipedia"
    const filterGroup = screen.getByRole("group", {
      name: "Lọc theo nguồn thuật ngữ",
    });
    await user.click(
      within(filterGroup).getByRole("button", { name: /Wikipedia/i })
    );
    await user.click(
      screen.getByRole("button", { name: /Chọn tất cả Wikipedia/i })
    );

    // Switch back to Tất cả: ONLY wiki is checked, asr_raw remains unchecked
    await user.click(
      within(filterGroup).getByRole("button", { name: /Tất cả/i })
    );
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ stagflation" })
    ).not.toBeChecked();

    // Manually check stagflation, remove noisy variant chip ("nhiễu rác"), test undo, then remove again
    await user.click(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ stagflation" })
    );
    await user.click(
      screen.getByRole("button", { name: "Gỡ biến thể nhiễu rác" })
    );
    expect(
      screen.queryByRole("button", { name: "Gỡ biến thể nhiễu rác" })
    ).not.toBeInTheDocument();

    // Undo restores the removed variant
    await user.click(screen.getByRole("button", { name: "Hoàn tác" }));
    expect(
      screen.getByRole("button", { name: "Gỡ biến thể nhiễu rác" })
    ).toBeInTheDocument();

    // Remove noisy variant again for submission
    await user.click(
      screen.getByRole("button", { name: "Gỡ biến thể nhiễu rác" })
    );

    // Toggle keep_english on stagflation row
    const stagflationRow = screen
      .getByRole("checkbox", { name: "Chọn thuật ngữ stagflation" })
      .closest("li") as HTMLElement;
    const keepEnglishBtn = within(stagflationRow).getByRole("button", {
      name: "Giữ tiếng Anh",
    });
    expect(keepEnglishBtn).toHaveAttribute("aria-pressed", "true");
    await user.click(keepEnglishBtn);
    expect(keepEnglishBtn).toHaveAttribute("aria-pressed", "false");

    // Check "Lưu thành gói để dùng lại" and verify prefilled domain name
    await user.click(
      screen.getByRole("checkbox", { name: /Lưu thành gói để dùng lại/i })
    );
    const glossaryInput = screen.getByLabelText("Tên gói");
    expect(glossaryInput).toHaveValue("Kinh tế vĩ mô");

    // Click "Bắt đầu chuyển đổi"
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    // Wait for Step 5 completion
    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });

    // Verify saveGlossary called BEFORE startRun
    expect(callOrder).toEqual(["saveGlossary", "startRun"]);

    const expectedApprovedTerms = [
      {
        ...SAMPLE_CANDIDATES.candidates[0].term,
        variants: ["gi đi pi", "gê đê pê"],
        keep_english: true,
      },
      {
        ...SAMPLE_CANDIDATES.candidates[1].term,
        variants: ["stắc phờ lây sần"],
        keep_english: false,
      },
    ];

    expect(api.saveGlossary).toHaveBeenCalledWith("sess-123", {
      domain: "Kinh tế vĩ mô",
      approved_terms: expectedApprovedTerms,
    });
    expect(api.startRun).toHaveBeenCalledWith("sess-123", {
      domain: null,
      skip: false,
      keep_original: true,
      approved_terms: expectedApprovedTerms,
      read_mode: "smooth",
    });

    // Verify onComplete is NOT auto-called
    expect(onComplete).not.toHaveBeenCalled();

    // Clicking "Xem lại & chỉnh sửa chi tiết" invokes onComplete
    await user.click(
      screen.getByRole("button", { name: /Xem lại & chỉnh sửa chi tiết/i })
    );
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onComplete).toHaveBeenCalledWith({
      sessionId: "sess-123",
      result: SAMPLE_RESULT,
      filename: "bai-giang.mp3",
    });

    // Clicking "Kết thúc phiên & chuyển tệp mới" + confirming calls deleteSession and resets to Step 1
    await user.click(
      screen.getByRole("button", { name: /Kết thúc phiên & chuyển tệp mới/i })
    );
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await screen.findByRole("heading", { name: "Tải tệp bài giảng" });
    expect(api.deleteSession).toHaveBeenCalledWith("sess-123");
    expect(
      screen.queryByRole("button", { name: /^Kết thúc phiên$/i })
    ).not.toBeInTheDocument();
  });

  it("sends skip=true when 0 candidates are approved on new_topic (never 400)", async () => {
    const user = userEvent.setup();
    const api = createMockApi();

    render(<Wizard api={api} pollIntervalMs={10} />);
    await uploadAndProceedToTopic(user);

    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
    await user.type(screen.getByLabelText("Tên đề tài"), "Kinh tế vĩ mô");
    await user.click(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    );

    await screen.findByRole("heading", { name: "Duyệt danh sách thuật ngữ" });

    const continueNoGlossaryBtn = screen.getByRole("button", {
      name: /Tiếp tục chuyển đổi \(không dùng gói\)/i,
    });
    await user.click(continueNoGlossaryBtn);

    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(api.saveGlossary).not.toHaveBeenCalled();
    expect(api.startRun).toHaveBeenCalledWith("sess-123", {
      domain: null,
      skip: true,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });
  });

  it("preserves candidate selections and blocks startRun when saveGlossary rejects", async () => {
    const user = userEvent.setup();
    const saveGlossary = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Tên gói thuật ngữ không hợp lệ.",
          "Hãy đặt tên gói ngắn gọn bằng chữ, số hoặc dấu cách.",
          400
        )
      )
      .mockResolvedValueOnce({
        domain: "kinh_te",
        saved_count: 1,
        filename: "kinh_te.json",
      });

    const api = createMockApi({ saveGlossary });

    render(<Wizard api={api} pollIntervalMs={10} />);
    await uploadAndProceedToTopic(user);

    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
    await user.type(screen.getByLabelText("Tên đề tài"), "Kinh tế vĩ mô");
    await user.click(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    );

    await screen.findByRole("heading", { name: "Duyệt danh sách thuật ngữ" });

    // Select GDP and remove one variant
    await user.click(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    );
    await user.click(
      screen.getByRole("button", { name: "Gỡ biến thể gê đê pê" })
    );
    await user.click(
      screen.getByRole("checkbox", { name: /Lưu thành gói để dùng lại/i })
    );

    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    // Displays Vietnamese error & hint, does NOT call startRun, preserves selection & edit
    expect(
      await screen.findByText("Tên gói thuật ngữ không hợp lệ.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Hãy đặt tên gói ngắn gọn bằng chữ, số hoặc dấu cách.")
    ).toBeInTheDocument();
    expect(api.startRun).not.toHaveBeenCalled();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    ).toBeChecked();
    expect(
      screen.queryByRole("button", { name: "Gỡ biến thể gê đê pê" })
    ).not.toBeInTheDocument();

    // Fix name and retry successfully
    const glossaryInput = screen.getByLabelText("Tên gói");
    await user.clear(glossaryInput);
    await user.type(glossaryInput, "kinh_te");
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(saveGlossary).toHaveBeenCalledTimes(2);
    expect(api.startRun).toHaveBeenCalledTimes(1);
  });

  it("displays message_vi and hint_vi with working retry across Upload, Topic, Prepare, and Convert errors", async () => {
    const user = userEvent.setup();

    const uploadAudioFile = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Tệp âm thanh vượt quá giới hạn dung lượng.",
          "Hãy nén tệp nhỏ hơn 500 MB rồi thử lại.",
          413
        )
      )
      .mockResolvedValue({ duration: 120, filename: "bai-giang.mp3" });

    const startPrepare = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Không thể khởi tạo hàng đợi chuẩn bị.",
          "Kiểm tra backend rồi bấm thử lại.",
          503
        )
      )
      .mockResolvedValue({ status: "queued", session_id: "sess-123" });

    let statusCall = 0;
    const getStatus = vi.fn().mockImplementation(async () => {
      statusCall += 1;
      if (statusCall === 1) {
        return {
          stage: "tra cứu Wikipedia",
          progress: 0.2,
          error: {
            message_vi: "Không kết nối được Wikipedia.",
            hint_vi: "Kiểm tra mạng hoặc thử lại bước chuẩn bị.",
          },
          state: "error",
          job_type: "prepare",
        } satisfies StatusResponse;
      }
      if (statusCall === 2) {
        return {
          stage: "hoàn tất",
          progress: 1,
          error: null,
          state: "done",
          job_type: "prepare",
        } satisfies StatusResponse;
      }
      if (statusCall === 3) {
        return {
          stage: "ASR",
          progress: 0.35,
          error: {
            message_vi: "Quá trình nhận dạng giọng nói bị lỗi.",
            hint_vi: "Bấm thử lại để khởi chạy lại chuyển đổi.",
          },
          state: "error",
          job_type: "run",
        } satisfies StatusResponse;
      }
      return {
        stage: "hoàn tất",
        progress: 1,
        error: null,
        state: "done",
        job_type: "run",
      } satisfies StatusResponse;
    });

    const api = createMockApi({
      uploadAudioFile,
      startPrepare,
      getStatus,
    });

    render(<Wizard api={api} pollIntervalMs={10} />);

    // 1) Upload error + retry
    const file = new File(["audio"], "bai-giang.mp3", { type: "audio/mpeg" });
    await user.upload(
      screen.getByLabelText("Tệp bài giảng âm thanh hoặc video"),
      file
    );

    expect(
      await screen.findByText("Tệp âm thanh vượt quá giới hạn dung lượng.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Hãy nén tệp nhỏ hơn 500 MB rồi thử lại.")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Thử lại" }));
    await screen.findByText("Đã tải tệp sẵn sàng");
    await user.click(
      screen.getByRole("button", { name: /Tiếp tục chọn chủ đề/i })
    );

    // 2) Step 2 submit (startPrepare) error + retry (inputs kept intact)
    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
    await user.type(screen.getByLabelText("Tên đề tài"), "Kinh tế vĩ mô");
    await user.click(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    );

    expect(
      await screen.findByText("Không thể khởi tạo hàng đợi chuẩn bị.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Kiểm tra backend rồi bấm thử lại.")
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Tên đề tài")).toHaveValue("Kinh tế vĩ mô");

    await user.click(screen.getByRole("button", { name: "Thử lại" }));

    // 3) Step 3 polling error + retry
    expect(
      await screen.findByText("Không kết nối được Wikipedia.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Kiểm tra mạng hoặc thử lại bước chuẩn bị.")
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: /Thử lại bước chuẩn bị/i })
    );
    await screen.findByRole("heading", { name: "Duyệt danh sách thuật ngữ" });
    expect(startPrepare).toHaveBeenCalledTimes(3);

    // 4) Step 5 polling error + retry
    await user.click(
      screen.getByRole("button", {
        name: /Tiếp tục chuyển đổi \(không dùng gói\)/i,
      })
    );

    expect(
      await screen.findByText("Quá trình nhận dạng giọng nói bị lỗi.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Bấm thử lại để khởi chạy lại chuyển đổi.")
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: /Thử lại chuyển đổi/i })
    );

    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(api.startRun).toHaveBeenCalledTimes(2);
  });

  it("allows ending session from the header button best-effort even if deleteSession fails, and App mounts Wizard", async () => {
    const user = userEvent.setup();
    const api = createMockApi({
      deleteSession: vi
        .fn()
        .mockRejectedValue(new ApiClientError("Không tìm thấy phiên.", "", 404)),
    });

    const { unmount } = render(<Wizard api={api} pollIntervalMs={10} />);
    await uploadAndProceedToTopic(user);

    await user.click(screen.getByRole("button", { name: /^Kết thúc phiên$/i }));
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Tải tệp bài giảng" })
      ).toBeInTheDocument();
    });
    expect(api.deleteSession).toHaveBeenCalledWith("sess-123");

    unmount();

    // App mounts Wizard cleanly
    render(<App />);
    expect(
      screen.getByRole("heading", { name: "Tải tệp bài giảng" })
    ).toBeInTheDocument();
  });

  it("sends empty approved_terms on existing-domain fast path after backtracking from Step 4", async () => {
    const user = userEvent.setup();
    const api = createMockApi();

    render(<Wizard api={api} pollIntervalMs={10} />);
    await uploadAndProceedToTopic(user);

    // Step 2: pick new_topic -> Prepare -> Step 4
    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
    await user.type(screen.getByLabelText("Tên đề tài"), "Kinh tế vĩ mô");
    await user.click(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    );

    await screen.findByRole("heading", { name: "Duyệt danh sách thuật ngữ" });

    // Tick a candidate on Step 4
    await user.click(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    );
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    ).toBeChecked();

    // Backtrack to Step 2
    await user.click(
      screen.getByRole("button", { name: /Quay lại Chủ đề/i })
    );
    await screen.findByRole("heading", { name: "Chọn chủ đề & thuật ngữ" });

    // Pick existing domain cntt without transcript detection
    const cnttBtn = await screen.findByRole("button", {
      name: /Công nghệ thông tin/i,
    });
    await user.click(cnttBtn);
    expect(
      screen.getByRole("checkbox", {
        name: /Phát hiện thêm thuật ngữ từ chính bản ghi/i,
      })
    ).not.toBeChecked();

    // Start fast-path conversion
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    const completionHeading = await screen.findByRole("heading", {
      name: "Chuyển đổi hoàn tất",
    });
    expect(completionHeading).toHaveFocus();
    expect(api.startRun).toHaveBeenCalledTimes(1);
    expect(api.startRun).toHaveBeenCalledWith("sess-123", {
      domain: "cntt",
      skip: false,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });
  });

  it("clears Step 1 upload error alert and ignores stale in-flight upload after Header End Session", async () => {
    const user = userEvent.setup();

    // Part A: Upload error on Step 1 cleared by Header "Kết thúc phiên"
    const apiErr = createMockApi({
      uploadAudioFile: vi
        .fn()
        .mockRejectedValueOnce(
          new ApiClientError(
            "Không thể tải tệp âm thanh.",
            "Thử tải lại tệp.",
            500
          )
        ),
    });

    const { unmount } = render(<Wizard api={apiErr} pollIntervalMs={10} />);

    const file1 = new File(["audio"], "loi.mp3", { type: "audio/mpeg" });
    await user.upload(
      screen.getByLabelText("Tệp bài giảng âm thanh hoặc video"),
      file1
    );

    expect(
      await screen.findByText("Không thể tải tệp âm thanh.")
    ).toBeInTheDocument();

    // Header End Session is visible because createSession succeeded before upload failed
    await user.click(screen.getByRole("button", { name: /^Kết thúc phiên$/i }));
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await waitFor(() => {
      expect(
        screen.queryByRole("button", { name: /^Kết thúc phiên$/i })
      ).not.toBeInTheDocument();
    });
    expect(
      screen.queryByText("Không thể tải tệp âm thanh.")
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    unmount();

    // Part B: In-flight upload on Step 1 resolves AFTER Header "Kết thúc phiên"
    let resolveInFlightUpload:
      | ((val: { duration: number; filename: string }) => void)
      | undefined;
    const apiInFlight = createMockApi({
      uploadAudioFile: vi.fn(
        () =>
          new Promise<{ duration: number; filename: string }>((resolve) => {
            resolveInFlightUpload = resolve;
          })
      ),
    });

    render(<Wizard api={apiInFlight} pollIntervalMs={10} />);

    const file2 = new File(["audio"], "dang-tai.mp3", { type: "audio/mpeg" });
    await user.upload(
      screen.getByLabelText("Tệp bài giảng âm thanh hoặc video"),
      file2
    );

    // Wait until createSession completed and Header "Kết thúc phiên" appears while upload is still pending
    const endBtn = await screen.findByRole("button", {
      name: /^Kết thúc phiên$/i,
    });
    await user.click(endBtn);
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await waitFor(() => {
      expect(
        screen.queryByRole("button", { name: /^Kết thúc phiên$/i })
      ).not.toBeInTheDocument();
    });

    // Resolve the stale in-flight upload after session was deleted/reset
    resolveInFlightUpload?.({ duration: 90, filename: "dang-tai.mp3" });
    await Promise.resolve();
    await new Promise((r) => setTimeout(r, 20));

    // Must NOT populate uploadedFile or enable Continue with sessionId === null
    expect(screen.queryByText("Đã tải tệp sẵn sàng")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Tiếp tục chọn chủ đề/i })
    ).toBeDisabled();
    expect(
      screen.queryByRole("button", { name: /^Kết thúc phiên$/i })
    ).not.toBeInTheDocument();
  });

  it("App transitions from Step 5 completion into Review Studio, saves edits, and returns to Step 1 on end session", async () => {
    const user = userEvent.setup();
    const api = createMockApi();

    render(<App api={api} pollIntervalMs={10} />);

    await uploadAndProceedToTopic(user);
    await user.click(screen.getByRole("radio", { name: /Bỏ qua chủ đề/i }));
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    await screen.findByRole("heading", { name: /Chuyển đổi hoàn tất/i });
    await user.click(
      screen.getByRole("button", { name: /Xem lại & chỉnh sửa chi tiết/i })
    );

    // Review Studio opens with filename, audio waveform, and tabs
    await screen.findByRole("heading", { name: "bai-giang.mp3" });
    expect(screen.getByRole("tab", { name: /Phụ đề/i })).toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: /Thuật ngữ đã thay/i })
    ).toBeInTheDocument();

    // Edit subtitle and save
    const editor = screen.getByDisplayValue("Hôm nay học GDP.");
    await user.clear(editor);
    await user.type(editor, "Hôm nay học GDP chuẩn.");
    await user.click(screen.getByRole("button", { name: /Lưu chỉnh sửa/i }));

    await waitFor(() => {
      expect(api.updateEdits).toHaveBeenCalledWith("sess-123", {
        segments: [
          {
            id: 0,
            start: 0,
            end: 5,
            text: "Hôm nay học GDP chuẩn.",
            words: null,
          },
        ],
        paragraphs: [{ start: 0, end: 5, text: "Hôm nay học GDP." }],
      });
    });

    // End session from Review Studio returns to Step 1
    await user.click(screen.getByRole("button", { name: /Kết thúc phiên/i }));
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await screen.findByRole("heading", { name: /Tải tệp bài giảng/i });
    expect(api.deleteSession).toHaveBeenCalledWith("sess-123");
  });
});
