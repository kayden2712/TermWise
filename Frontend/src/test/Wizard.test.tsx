import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiClientError } from "../api/client";
import type {
  ApiClient,
  DomainsResponse,
  ResultResponse,
  StatusResponse,
} from "../api/types";
import { App } from "../App";
import { Wizard } from "../pages/Wizard";

const SAMPLE_DOMAINS: DomainsResponse = {
  domains: [
    { id: "cntt", name: "cntt", term_count: 42 },
    { id: "y_hoc", name: "Y học", term_count: 35 },
  ],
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
    uploadContextDoc: vi
      .fn()
      .mockResolvedValue({ filename: "slides.pdf", char_count: 850 }),
    deleteContextDoc: vi.fn().mockResolvedValue({ deleted: true }),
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
  await screen.findByRole("heading", { name: "Chủ đề & Tùy chọn" });
}

describe("Wizard E2E Integration (3-step flow)", () => {
  it("runs directly with empty topic (optional) and renders 4 download links", async () => {
    const user = userEvent.setup();
    const api = createMockApi();

    render(<Wizard api={api} pollIntervalMs={10} />);

    expect(
      screen.getByRole("link", { name: "Chuyển đến nội dung chính" })
    ).toHaveAttribute("href", "#main-content");
    expect(screen.getByText("Termwise")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /^Kết thúc phiên$/i })
    ).not.toBeInTheDocument();

    await uploadAndProceedToTopic(user);

    expect(
      screen.getByRole("button", { name: /^Kết thúc phiên$/i })
    ).toBeInTheDocument();

    const step2Heading = screen.getByRole("heading", {
      name: "Chủ đề & Tùy chọn",
    });
    expect(step2Heading).toHaveFocus();

    // Primary button enabled immediately since topic is optional
    const startBtn = screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i });
    expect(startBtn).toBeEnabled();

    const keepOriginalCheckbox = screen.getByRole("checkbox", {
      name: /Giữ nguyên thuật ngữ gốc/i,
    });
    expect(keepOriginalCheckbox).toBeChecked();

    await user.click(startBtn);

    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(api.startRun).toHaveBeenCalledTimes(1);
    expect(api.startRun).toHaveBeenCalledWith("sess-123", {
      topic: null,
      title: null,
      description: null,
      speaker: null,
      company: null,
      keep_original: true,
      read_mode: "smooth",
    });

    expect(screen.getByRole("link", { name: /\.SRT/i })).toHaveAttribute(
      "href",
      "/api/sessions/sess-123/files/srt"
    );
    expect(screen.getByRole("link", { name: /\.VTT/i })).toHaveAttribute(
      "href",
      "/api/sessions/sess-123/files/vtt"
    );
    expect(screen.getByRole("link", { name: /\.TXT/i })).toHaveAttribute(
      "href",
      "/api/sessions/sess-123/files/txt"
    );
    expect(screen.getByRole("link", { name: /\.DOCX/i })).toHaveAttribute(
      "href",
      "/api/sessions/sess-123/files/docx"
    );
  });

  it("sends entered topic or selected saved glossary chip to /run, calls onComplete on CTA, and deletes session", async () => {
    const user = userEvent.setup();
    const onComplete = vi.fn();
    const api = createMockApi();

    render(<Wizard api={api} pollIntervalMs={10} onComplete={onComplete} />);
    await uploadAndProceedToTopic(user);

    const cnttChip = await screen.findByRole("button", { name: /cntt/i });
    await user.click(cnttChip);
    expect(screen.getByLabelText(/Đề tài bài giảng/i)).toHaveValue("cntt");

    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(api.startRun).toHaveBeenCalledWith("sess-123", {
      topic: "cntt",
      title: null,
      description: null,
      speaker: null,
      company: null,
      keep_original: true,
      read_mode: "smooth",
    });

    expect(onComplete).not.toHaveBeenCalled();

    await user.click(
      screen.getByRole("button", { name: /Xem lại & chỉnh sửa chi tiết/i })
    );
    expect(onComplete).toHaveBeenCalledWith({
      sessionId: "sess-123",
      result: SAMPLE_RESULT,
      filename: "bai-giang.mp3",
    });

    await user.click(
      screen.getByRole("button", { name: /Kết thúc phiên & chuyển tệp mới/i })
    );
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await screen.findByRole("heading", { name: "Tải tệp bài giảng" });
    expect(api.deleteSession).toHaveBeenCalledWith("sess-123");
  });

  it("sends optional lecture metadata from Step 2 to startRun and displays 8 two-pass milestones in Step 3", async () => {
    const user = userEvent.setup();
    let statusCalls = 0;
    const api = createMockApi({
      getStatus: vi.fn().mockImplementation(async () => {
        statusCalls += 1;
        if (statusCalls === 1) {
          return {
            stage: "nhận diện chủ đề & glossary",
            progress: 0.45,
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
    });

    render(<Wizard api={api} pollIntervalMs={80} />);
    await uploadAndProceedToTopic(user);

    await user.type(screen.getByLabelText(/Tiêu đề bài giảng/i), "RAG thực chiến");
    await user.type(screen.getByLabelText(/Mô tả ngắn/i), "Vector DB và reranking");
    await user.type(screen.getByLabelText(/Diễn giả/i), "Lê Minh");
    await user.type(screen.getByLabelText(/Công ty/i), "Termwise Lab");

    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    expect(
      await screen.findByText(/Giai đoạn hiện tại: nhận diện chủ đề & glossary/)
    ).toBeInTheDocument();

    for (const milestone of [
      "đang chờ",
      "tiền xử lý",
      "ASR lượt 1 (thô)",
      "nhận diện chủ đề & glossary",
      "ASR lượt 2",
      "sửa lỗi & đánh dấu nghi ngờ",
      "xuất tệp",
      "hoàn tất",
    ]) {
      expect(screen.getByText(milestone)).toBeInTheDocument();
    }

    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(api.startRun).toHaveBeenCalledWith("sess-123", {
      topic: null,
      title: "RAG thực chiến",
      description: "Vector DB và reranking",
      speaker: "Lê Minh",
      company: "Termwise Lab",
      keep_original: true,
      read_mode: "smooth",
    });
  });

  it("displays message_vi and hint_vi with working retry across Upload, Topic submit, and Convert errors", async () => {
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

    const startRun = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Không thể khởi tạo hàng đợi chuyển đổi.",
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
      startRun,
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

    await user.click(screen.getByRole("button", { name: "Thử lại" }));
    await screen.findByText("Đã tải tệp sẵn sàng");
    await user.click(
      screen.getByRole("button", { name: /Tiếp tục chọn chủ đề/i })
    );

    // 2) Step 2 submit error + retry
    await user.type(screen.getByLabelText(/Đề tài bài giảng/i), "Kinh tế vĩ mô");
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    expect(
      await screen.findByText("Không thể khởi tạo hàng đợi chuyển đổi.")
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Đề tài bài giảng/i)).toHaveValue(
      "Kinh tế vĩ mô"
    );

    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );

    // 3) Step 3 polling error + retry
    expect(
      await screen.findByText("Quá trình nhận dạng giọng nói bị lỗi.")
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: /Thử lại chuyển đổi/i })
    );

    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    expect(startRun).toHaveBeenCalledTimes(3);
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

    await screen.findByRole("heading", { name: "Tải tệp bài giảng" });
    unmount();

    render(<App />);
    expect(
      screen.getByRole("heading", { name: "Tải tệp bài giảng" })
    ).toBeInTheDocument();
  });

  it("switches between Chuyển đổi and Đánh giá in App header without losing Wizard or Review Studio state", async () => {
    const user = userEvent.setup();
    const api = createMockApi({
      listExperiments: vi.fn().mockResolvedValue({ runs: [] }),
    });

    render(<App api={api} pollIntervalMs={10} />);

    // Advance to Step 2 and enter a topic so we verify state preservation
    await uploadAndProceedToTopic(user);
    await user.type(screen.getByLabelText(/Đề tài bài giảng/i), "Học máy");

    // Click "Đánh giá" in header -> opens Evaluation page
    await user.click(screen.getByRole("button", { name: /^Đánh giá$/i }));
    expect(
      await screen.findByRole("heading", {
        name: /Đánh giá & Đối chiếu chất lượng/i,
      })
    ).toBeInTheDocument();
    expect(document.querySelectorAll("#main-content")).toHaveLength(1);

    // Click "Chuyển đổi" in header -> returns to Step 2 without losing topic state
    await user.click(screen.getByRole("button", { name: /^Chuyển đổi$/i }));
    expect(
      screen.getByRole("heading", { name: "Chủ đề & Tùy chọn" })
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Đề tài bài giảng/i)).toHaveValue("Học máy");

    // Complete conversion and open Review Studio
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );
    await screen.findByRole("heading", { name: "Chuyển đổi hoàn tất" });
    await user.click(
      screen.getByRole("button", { name: /Xem lại & chỉnh sửa chi tiết/i })
    );

    expect(
      await screen.findByRole("heading", { name: "bai-giang.mp3" })
    ).toBeInTheDocument();

    // Click "Đánh giá phiên này" shortcut -> opens Evaluation prefilled with session_id & filename
    await user.click(
      screen.getByRole("button", { name: /Đánh giá phiên này/i })
    );
    expect(
      await screen.findByRole("heading", {
        name: /Đánh giá & Đối chiếu chất lượng/i,
      })
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Mã phiên/i)).toHaveValue("sess-123");
    const evalPanel = screen.getByRole("tabpanel");
    expect(within(evalPanel).getByText("bai-giang.mp3")).toBeInTheDocument();

    // Switching back to "Chuyển đổi" preserves Review Studio session
    await user.click(screen.getByRole("button", { name: /^Chuyển đổi$/i }));
    expect(
      screen.getByRole("heading", { name: "bai-giang.mp3" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Đánh giá phiên này/i })
    ).toBeInTheDocument();
  });
});
