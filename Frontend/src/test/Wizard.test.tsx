// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiClientError } from "../api/client";
import type {
  ApiClient,
  CandidatesResponse,
  DomainsResponse,
  ResultResponse,
  StatusResponse,
} from "../api/types";
import { Wizard } from "../pages/Wizard";

const SAMPLE_DOMAINS: DomainsResponse = {
  domains: [
    { id: "cntt", name: "Công nghệ thông tin", term_count: 210 },
    { id: "y-khoa", name: "Y khoa", term_count: 145 },
  ],
};

const SAMPLE_CANDIDATES: CandidatesResponse = {
  candidates: [
    {
      term: {
        term: "GDP",
        variants: ["gi đi pi"],
        keep_english: true,
        vi_equivalent: "Tổng sản phẩm nội địa",
        source: "wiki",
        source_title: "Tổng sản phẩm nội địa",
        source_page: "https://vi.wikipedia.org/wiki/GDP",
        retrieved_at: "2026-12-12T00:00:00Z",
        score: 0.96,
      },
      evidence: [],
      status: "verified",
      flags: [],
    },
    {
      term: {
        term: "Inflation",
        variants: ["in phờ lây sần", "biến thể sai"],
        keep_english: false,
        vi_equivalent: "Lạm phát",
        source: "asr_raw",
        source_title: null,
        source_page: null,
        retrieved_at: null,
        score: 0.84,
      },
      evidence: [
        {
          variant: "in phờ lây sần",
          segment_id: 1,
          sentence: "Tỷ lệ in phờ lây sần tăng cao trong năm nay.",
          replaced: "Tỷ lệ Inflation tăng cao trong năm nay.",
          match_count: 4,
        },
        {
          variant: "in phờ lây sần",
          segment_id: 2,
          sentence: "Cần kiểm soát in phờ lây sần ổn định.",
          replaced: "Cần kiểm soát Inflation ổn định.",
          match_count: 4,
        },
      ],
      status: "unverified",
      flags: ["khớp nhiều đoạn"],
    },
  ],
  warnings: [],
};

const SAMPLE_RESULT: ResultResponse = {
  raw: [{ id: 1, start: 0, end: 5, text: "bản ghi thô", words: null }],
  processed: [
    { id: 1, start: 0, end: 5, text: "Tỷ lệ Inflation tăng cao.", words: null },
  ],
  paragraphs: [{ start: 0, end: 5, text: "Tỷ lệ Inflation tăng cao." }],
  replacements: [
    {
      segment_id: 1,
      original: "in phờ lây sần",
      replaced: "Inflation",
      score: 0.92,
    },
  ],
  summary: {
    overall: "Bài giảng về kinh tế vĩ mô.",
    sections: [],
    keywords: ["GDP", "Inflation"],
    questions: [],
    warnings: [],
  },
  warnings: [],
  duration: 185,
  files: ["srt", "vtt", "txt", "docx"],
  rtf: { total: 0.35 },
};

function createMockClient(overrides: Partial<ApiClient> = {}): ApiClient {
  return {
    getDomains: vi.fn().mockResolvedValue(SAMPLE_DOMAINS),
    createSession: vi.fn().mockResolvedValue({ session_id: "sess-1" }),
    uploadAudioFile: vi
      .fn()
      .mockImplementation(async (_sessionId, file, onProgress) => {
        onProgress?.({ loaded: file.size, total: file.size, percent: 100 });
        return { duration: 185, filename: file.name };
      }),
    uploadUserTerms: vi.fn().mockResolvedValue({ count: 5 }),
    uploadReferenceDoc: vi.fn().mockResolvedValue({ chars: 1200 }),
    startPrepare: vi
      .fn()
      .mockResolvedValue({ status: "queued", session_id: "sess-1" }),
    getCandidates: vi.fn().mockResolvedValue(SAMPLE_CANDIDATES),
    saveGlossary: vi.fn().mockResolvedValue({
      domain: "Kinh tế học",
      saved_count: 2,
      filename: "kinh-te-hoc.json",
    }),
    startRun: vi
      .fn()
      .mockResolvedValue({ status: "queued", session_id: "sess-1" }),
    getStatus: vi.fn().mockResolvedValue({
      stage: "hoàn tất",
      progress: 1,
      error: null,
      state: "done",
      job_type: "run",
    } satisfies StatusResponse),
    getResult: vi.fn().mockResolvedValue(SAMPLE_RESULT),
    deleteSession: vi
      .fn()
      .mockResolvedValue({ deleted: true, session_id: "sess-1" }),
    getDownloadUrl: vi.fn(
      (sessionId, format) => `/api/sessions/${sessionId}/files/${format}`
    ),
    ...overrides,
  };
}

async function uploadLectureAndContinue(
  user: ReturnType<typeof userEvent.setup>,
  filename = "bai-giang.mp3"
) {
  const input = screen.getByLabelText("Chọn tệp bài giảng âm thanh hoặc video");
  const file = new File(["audio-bytes"], filename, { type: "audio/mpeg" });
  await user.upload(input, file);

  const nextBtn = await screen.findByRole("button", {
    name: /Tiếp tục chọn chủ đề/i,
  });
  await waitFor(() => expect(nextBtn).toBeEnabled());
  await user.click(nextBtn);
  await screen.findByRole("heading", {
    name: /Chọn chủ đề và cách xử lý thuật ngữ/i,
  });
}

describe("Wizard E2E Integration", () => {
  it("runs fast-path Skip flow without calling /prepare, renders 4 download links, and resets session on end", async () => {
    const user = userEvent.setup();
    const client = createMockClient();

    render(<Wizard client={client} pollIntervalMs={10} />);

    // Skip link & header without session button initially
    const skipLink = screen.getByRole("link", {
      name: "Chuyển đến nội dung chính",
    });
    expect(skipLink).toHaveAttribute("href", "#wizard-main");
    expect(
      screen.queryByRole("button", { name: /^Kết thúc phiên$/i })
    ).not.toBeInTheDocument();

    // Step 1 -> Step 2
    await uploadLectureAndContinue(user);

    // Header "Kết thúc phiên" button should now appear
    expect(
      screen.getByRole("button", { name: /^Kết thúc phiên$/i })
    ).toBeInTheDocument();

    // Step 2: primary start button disabled initially & keep_original checked by default
    const startBtn = screen.getByRole("button", {
      name: /Bắt đầu chuyển đổi/i,
    });
    expect(startBtn).toBeDisabled();

    const keepOriginalCheckbox = screen.getByRole("checkbox", {
      name: /Giữ nguyên thuật ngữ gốc/i,
    });
    expect(keepOriginalCheckbox).toBeChecked();

    // Select "Bỏ qua chủ đề"
    await user.click(
      screen.getByRole("radio", { name: /Bỏ qua chủ đề/i })
    );
    expect(startBtn).toBeEnabled();

    await user.click(startBtn);

    // Must NOT call startPrepare; calls startRun directly
    await waitFor(() => {
      expect(client.startRun).toHaveBeenCalledTimes(1);
    });
    expect(client.startPrepare).not.toHaveBeenCalled();
    expect(client.startRun).toHaveBeenCalledWith("sess-1", {
      domain: null,
      skip: true,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });

    // Step 5 completes & shows all 4 download links
    await screen.findByRole("heading", { name: /Chuyển đổi hoàn tất/i });

    const expectedFormats = [
      { label: /\.SRT/i, href: "/api/sessions/sess-1/files/srt" },
      { label: /\.VTT/i, href: "/api/sessions/sess-1/files/vtt" },
      { label: /\.TXT/i, href: "/api/sessions/sess-1/files/txt" },
      { label: /\.DOCX/i, href: "/api/sessions/sess-1/files/docx" },
    ];
    for (const fmt of expectedFormats) {
      const link = screen.getByRole("link", { name: fmt.label });
      expect(link).toHaveAttribute("href", fmt.href);
    }

    // End session & start fresh -> calls deleteSession and resets to Step 1
    await user.click(
      screen.getByRole("button", { name: /Kết thúc phiên & chuyển tệp mới/i })
    );
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await waitFor(() => {
      expect(client.deleteSession).toHaveBeenCalledWith("sess-1");
    });
    await screen.findByRole("heading", {
      name: /Tải lên bài giảng âm thanh hoặc video/i,
    });
    expect(
      screen.queryByRole("button", { name: /^Kết thúc phiên$/i })
    ).not.toBeInTheDocument();
  });

  it("runs existing-domain fast-path without calling /prepare", async () => {
    const user = userEvent.setup();
    const client = createMockClient();

    render(<Wizard client={client} pollIntervalMs={10} />);
    await uploadLectureAndContinue(user);

    // Select "Chọn lĩnh vực có sẵn" and pick "cntt"
    await user.click(
      screen.getByRole("radio", { name: /Chọn lĩnh vực có sẵn/i })
    );
    const cnttBtn = await screen.findByRole("button", {
      name: /Công nghệ thông tin/i,
    });
    await user.click(cnttBtn);

    const startBtn = screen.getByRole("button", {
      name: /Bắt đầu chuyển đổi/i,
    });
    expect(startBtn).toBeEnabled();
    await user.click(startBtn);

    await waitFor(() => {
      expect(client.startRun).toHaveBeenCalledTimes(1);
    });
    expect(client.startPrepare).not.toHaveBeenCalled();
    expect(client.startRun).toHaveBeenCalledWith("sess-1", {
      domain: "cntt",
      skip: false,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });

    await screen.findByRole("heading", { name: /Chuyển đổi hoàn tất/i });
  });

  it("runs full new-topic flow: prepare -> review candidates -> filter/edit -> save glossary -> run -> explicit onComplete", async () => {
    const user = userEvent.setup();
    const callOrder: string[] = [];
    const onComplete = vi.fn();

    let statusCalls = 0;
    const client = createMockClient({
      startPrepare: vi.fn().mockImplementation(async () => {
        callOrder.push("startPrepare");
        return { status: "queued", session_id: "sess-1" };
      }),
      getStatus: vi.fn().mockImplementation(async () => {
        statusCalls += 1;
        if (statusCalls === 1) {
          return {
            stage: "tra cứu Wikipedia",
            progress: 0.35,
            error: null,
            state: "running",
            job_type: "prepare",
          };
        }
        if (statusCalls === 2) {
          return {
            stage: "hoàn tất",
            progress: 1,
            error: null,
            state: "done",
            job_type: "prepare",
          };
        }
        return {
          stage: "hoàn tất",
          progress: 1,
          error: null,
          state: "done",
          job_type: "run",
        };
      }),
      saveGlossary: vi.fn().mockImplementation(async () => {
        callOrder.push("saveGlossary");
        return {
          domain: "Kinh tế học",
          saved_count: 2,
          filename: "kinh-te-hoc.json",
        };
      }),
      startRun: vi.fn().mockImplementation(async () => {
        callOrder.push("startRun");
        return { status: "queued", session_id: "sess-1" };
      }),
    });

    render(
      <Wizard client={client} pollIntervalMs={10} onComplete={onComplete} />
    );
    await uploadLectureAndContinue(user);

    // Step 2: choose "Nhập đề tài mới"
    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));

    // Verify "Phát hiện thuật ngữ từ chính bản ghi" auto-checked
    const transcriptCheckbox = screen.getByRole("checkbox", {
      name: /Phát hiện thuật ngữ từ chính bản ghi/i,
    });
    expect(transcriptCheckbox).toBeChecked();

    // Enter topic "Kinh tế học"
    const topicInput = screen.getByLabelText(/Tên đề tài hoặc môn học/i);
    await user.type(topicInput, "Kinh tế học");

    // Click "Chuẩn bị thuật ngữ"
    await user.click(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    );

    expect(client.startPrepare).toHaveBeenCalledWith("sess-1", {
      topic: "Kinh tế học",
      use_wiki: true,
      use_transcript: true,
    });

    // Step 3 polls -> Step 4 loads candidates
    await screen.findByRole("heading", { name: /Duyệt thuật ngữ ứng viên/i });

    // Assert asr_raw (and wiki) are NOT pre-checked
    const inflationCheckbox = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ Inflation",
    });
    const gdpCheckbox = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ GDP",
    });
    expect(inflationCheckbox).not.toBeChecked();
    expect(gdpCheckbox).not.toBeChecked();

    // Assert evidence sentence, replaced, match_count, and flag "khớp nhiều đoạn" render
    expect(screen.getByText("khớp nhiều đoạn")).toBeInTheDocument();
    expect(screen.getByText("Khớp 4 đoạn")).toBeInTheDocument();
    expect(
      screen.getByText(
        (_content, element) =>
          element?.tagName === "P" &&
          element.textContent ===
            "Tỷ lệ in phờ lây sần tăng cao trong năm nay."
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        (_content, element) =>
          element?.tagName === "P" &&
          element.textContent === "Tỷ lệ Inflation tăng cao trong năm nay."
      )
    ).toBeInTheDocument();

    // Filter by Wikipedia & click "Chọn tất cả Wikipedia"
    const filterGroup = screen.getByRole("group", {
      name: "Lọc theo nguồn thuật ngữ",
    });
    await user.click(
      within(filterGroup).getByRole("button", { name: /Wikipedia/i })
    );
    await user.click(
      screen.getByRole("button", { name: /^Chọn tất cả Wikipedia$/i })
    );
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    ).toBeChecked();

    // Switch back to "Tất cả" -> assert ONLY wiki checked, asr_raw STILL unchecked
    await user.click(
      within(filterGroup).getByRole("button", { name: /Tất cả/i })
    );
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Inflation" })
    ).not.toBeChecked();

    // Manually check asr_raw ("Inflation")
    await user.click(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Inflation" })
    );
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Inflation" })
    ).toBeChecked();

    // Remove bad variant chip -> test "Hoàn tác" restores -> remove again
    await user.click(
      screen.getByRole("button", { name: "Gỡ biến thể biến thể sai" })
    );
    expect(
      screen.queryByRole("button", { name: "Gỡ biến thể biến thể sai" })
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Hoàn tác/i }));
    expect(
      screen.getByRole("button", { name: "Gỡ biến thể biến thể sai" })
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Gỡ biến thể biến thể sai" })
    );

    // Toggle "Giữ tiếng Anh" on Inflation row (false -> true)
    const inflationRow = screen
      .getByRole("checkbox", { name: "Chọn thuật ngữ Inflation" })
      .closest("li")!;
    const keepEngBtn = within(inflationRow).getByRole("button", {
      name: /Giữ tiếng Anh/i,
    });
    expect(keepEngBtn).toHaveAttribute("aria-pressed", "false");
    await user.click(keepEngBtn);
    expect(keepEngBtn).toHaveAttribute("aria-pressed", "true");

    // Check "Lưu thành gói để dùng lại"
    await user.click(
      screen.getByRole("checkbox", { name: /Lưu thành gói để dùng lại/i })
    );
    const domainNameInput = screen.getByLabelText(/Tên gói lĩnh vực/i);
    expect(domainNameInput).toHaveValue("Kinh tế học");

    // Click "Bắt đầu chuyển đổi"
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    await screen.findByRole("heading", { name: /Chuyển đổi hoàn tất/i });

    // Assert saveGlossary called BEFORE startRun with edited terms
    expect(callOrder).toEqual(["startPrepare", "saveGlossary", "startRun"]);

    const expectedApproved = [
      {
        ...SAMPLE_CANDIDATES.candidates[0].term,
        variants: ["gi đi pi"],
        keep_english: true,
      },
      {
        ...SAMPLE_CANDIDATES.candidates[1].term,
        variants: ["in phờ lây sần"],
        keep_english: true,
      },
    ];

    expect(client.saveGlossary).toHaveBeenCalledWith("sess-1", {
      domain: "Kinh tế học",
      approved_terms: expectedApproved,
    });
    expect(client.startRun).toHaveBeenCalledWith("sess-1", {
      domain: null,
      skip: false,
      keep_original: true,
      approved_terms: expectedApproved,
      read_mode: "smooth",
    });

    // onComplete MUST NOT be called automatically
    expect(onComplete).not.toHaveBeenCalled();

    // Clicking "Xem lại & chỉnh sửa chi tiết" invokes onComplete with { sessionId, result }
    await user.click(
      screen.getByRole("button", { name: /Xem lại & chỉnh sửa chi tiết/i })
    );
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onComplete).toHaveBeenCalledWith({
      sessionId: "sess-1",
      result: SAMPLE_RESULT,
    });
  });

  it("sends skip: true and skips saveGlossary when 0 candidates are approved on new_topic", async () => {
    const user = userEvent.setup();
    const client = createMockClient({
      getStatus: vi.fn().mockResolvedValue({
        stage: "hoàn tất",
        progress: 1,
        error: null,
        state: "done",
        job_type: "prepare",
      }),
    });

    render(<Wizard client={client} pollIntervalMs={10} />);
    await uploadLectureAndContinue(user);

    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
    await user.type(
      screen.getByLabelText(/Tên đề tài hoặc môn học/i),
      "Kinh tế học"
    );
    await user.click(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    );

    await screen.findByRole("heading", { name: /Duyệt thuật ngữ ứng viên/i });

    // Tick 0 candidates -> CTA shows fallback label
    const fallbackBtn = screen.getByRole("button", {
      name: /Tiếp tục chuyển đổi \(không dùng gói\)/i,
    });
    await user.click(fallbackBtn);

    await waitFor(() => {
      expect(client.startRun).toHaveBeenCalledTimes(1);
    });
    expect(client.saveGlossary).not.toHaveBeenCalled();
    expect(client.startRun).toHaveBeenCalledWith("sess-1", {
      domain: null,
      skip: true,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });
  });

  it("preserves user selections and stays on Step 4 when saveGlossary fails with ApiClientError", async () => {
    const user = userEvent.setup();
    const client = createMockClient({
      getStatus: vi.fn().mockResolvedValue({
        stage: "hoàn tất",
        progress: 1,
        error: null,
        state: "done",
        job_type: "prepare",
      }),
      saveGlossary: vi
        .fn()
        .mockRejectedValue(
          new ApiClientError(
            "Tên gói lĩnh vực không hợp lệ.",
            "Không dùng ký tự '/' hoặc '..' trong tên gói.",
            400
          )
        ),
    });

    render(<Wizard client={client} pollIntervalMs={10} />);
    await uploadLectureAndContinue(user);

    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
    await user.type(
      screen.getByLabelText(/Tên đề tài hoặc môn học/i),
      "Kinh tế học"
    );
    await user.click(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    );

    await screen.findByRole("heading", { name: /Duyệt thuật ngữ ứng viên/i });

    // Select both candidates & enable save glossary
    await user.click(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Inflation" })
    );
    await user.click(
      screen.getByRole("checkbox", { name: /Lưu thành gói để dùng lại/i })
    );

    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    // Must stay on Step 4, show message_vi & hint_vi, NOT call startRun, keep ticks intact
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Tên gói lĩnh vực không hợp lệ.");
    expect(alert).toHaveTextContent(
      "Không dùng ký tự '/' hoặc '..' trong tên gói."
    );
    expect(client.startRun).not.toHaveBeenCalled();
    expect(
      screen.getByRole("heading", { name: /Duyệt thuật ngữ ứng viên/i })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ GDP" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Inflation" })
    ).toBeChecked();
  });

  it("displays message_vi and hint_vi on upload and run API errors and recovers on Retry", async () => {
    const user = userEvent.setup();
    const uploadAudioFile = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Định dạng tệp không được hỗ trợ.",
          "Hãy chọn tệp .mp3, .wav, .m4a hoặc .mp4 rồi thử lại.",
          400
        )
      )
      .mockResolvedValueOnce({ duration: 120, filename: "bai-giang.mp3" });

    const startRun = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Máy chủ chuyển đổi đang bận.",
          "Chờ vài giây rồi bấm Thử lại.",
          409
        )
      )
      .mockResolvedValueOnce({ status: "queued", session_id: "sess-1" });

    const client = createMockClient({ uploadAudioFile, startRun });

    render(<Wizard client={client} pollIntervalMs={10} />);

    // Step 1 upload fails first
    const input = screen.getByLabelText("Chọn tệp bài giảng âm thanh hoặc video");
    const file = new File(["audio-bytes"], "bai-giang.mp3", {
      type: "audio/mpeg",
    });
    await user.upload(input, file);

    const uploadAlert = await screen.findByRole("alert");
    expect(uploadAlert).toHaveTextContent("Định dạng tệp không được hỗ trợ.");
    expect(uploadAlert).toHaveTextContent(
      "Hãy chọn tệp .mp3, .wav, .m4a hoặc .mp4 rồi thử lại."
    );

    // Retry upload succeeds
    await user.click(screen.getByRole("button", { name: /Thử lại/i }));
    const nextBtn = await screen.findByRole("button", {
      name: /Tiếp tục chọn chủ đề/i,
    });
    await waitFor(() => expect(nextBtn).toBeEnabled());
    await user.click(nextBtn);

    // Step 2: skip -> startRun fails first
    await screen.findByRole("heading", {
      name: /Chọn chủ đề và cách xử lý thuật ngữ/i,
    });
    await user.click(screen.getByRole("radio", { name: /Bỏ qua chủ đề/i }));
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    const runAlert = await screen.findByRole("alert");
    expect(runAlert).toHaveTextContent("Máy chủ chuyển đổi đang bận.");
    expect(runAlert).toHaveTextContent("Chờ vài giây rồi bấm Thử lại.");

    // Retry startRun succeeds and transitions to Step 5 completion
    await user.click(screen.getByRole("button", { name: /Thử lại/i }));
    await screen.findByRole("heading", { name: /Chuyển đổi hoàn tất/i });
    expect(startRun).toHaveBeenCalledTimes(2);
  });

  it("supports ending the session from the header inline confirmation", async () => {
    const user = userEvent.setup();
    const client = createMockClient();

    render(<Wizard client={client} pollIntervalMs={10} />);
    await uploadLectureAndContinue(user);

    await user.click(screen.getByRole("button", { name: /^Kết thúc phiên$/i }));
    await user.click(screen.getByRole("button", { name: /Xác nhận xóa/i }));

    await waitFor(() => {
      expect(client.deleteSession).toHaveBeenCalledWith("sess-1");
    });
    await screen.findByRole("heading", {
      name: /Tải lên bài giảng âm thanh hoặc video/i,
    });
  });

  it("preserves skip-link keyboard focus on initial mount and moves focus to Step 2 h2 on step transition", async () => {
    const user = userEvent.setup();
    const client = createMockClient();

    render(<Wizard client={client} pollIntervalMs={10} />);

    const step1Heading = screen.getByRole("heading", {
      level: 2,
      name: /Tải lên bài giảng âm thanh hoặc video/i,
    });
    expect(step1Heading).not.toHaveFocus();

    // First Tab lands on the skip link instead of being stolen past it
    await user.tab();
    expect(
      screen.getByRole("link", { name: "Chuyển đến nội dung chính" })
    ).toHaveFocus();

    // Transitioning to Step 2 moves focus to Step 2's h2
    await uploadLectureAndContinue(user);
    const step2Heading = screen.getByRole("heading", {
      level: 2,
      name: /Chọn chủ đề và cách xử lý thuật ngữ/i,
    });
    expect(step2Heading).toHaveFocus();
  });
});
