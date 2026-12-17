import { useReducer } from "react";
import { describe, it, expect, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StepUpload } from "../components/StepUpload";
import { StepTopic } from "../components/StepTopic";
import { ApiClientError } from "../api/client";
import { initialWizardState, wizardReducer } from "../hooks/useWizardState";
import type {
  ApiClient,
  FileUploadResponse,
  UploadProgressInfo,
  WizardState,
} from "../api/types";

function createUploadApiMock(
  overrides?: Partial<Pick<ApiClient, "createSession" | "uploadAudioFile">>
): Pick<ApiClient, "createSession" | "uploadAudioFile"> {
  return {
    createSession: vi.fn().mockResolvedValue({ session_id: "sess-123" }),
    uploadAudioFile: vi.fn().mockResolvedValue({
      duration: 125,
      filename: "bai-giang.mp3",
    }),
    ...overrides,
  };
}

function createTopicApiMock(
  overrides?: Partial<
    Pick<
      ApiClient,
      "getDomains" | "uploadUserTerms" | "uploadContextDoc" | "deleteContextDoc"
    >
  >
): Pick<
  ApiClient,
  "getDomains" | "uploadUserTerms" | "uploadContextDoc" | "deleteContextDoc"
> {
  return {
    getDomains: vi.fn().mockResolvedValue({
      domains: [
        { id: "cntt", name: "cntt", term_count: 210 },
        { id: "y_hoc", name: "Y học", term_count: 85 },
      ],
    }),
    uploadUserTerms: vi.fn().mockResolvedValue({ count: 14 }),
    uploadContextDoc: vi
      .fn()
      .mockResolvedValue({ filename: "slides.pdf", char_count: 1450 }),
    deleteContextDoc: vi.fn().mockResolvedValue({ deleted: true }),
    ...overrides,
  };
}

interface StepTopicHarnessProps {
  api: Pick<
    ApiClient,
    "getDomains" | "uploadUserTerms" | "uploadContextDoc" | "deleteContextDoc"
  >;
  initialOverrides?: Partial<WizardState>;
  onBack?: () => void;
  onSubmit?: () => void | Promise<void>;
  isSubmitting?: boolean;
  submitError?: ApiClientError | null;
}

function StepTopicHarness({
  api,
  initialOverrides,
  onBack = vi.fn(),
  onSubmit = vi.fn(),
  isSubmitting = false,
  submitError = null,
}: StepTopicHarnessProps) {
  const [state, dispatch] = useReducer(wizardReducer, {
    ...initialWizardState,
    step: 2,
    sessionId: "sess-topic-1",
    ...initialOverrides,
  });

  return (
    <StepTopic
      api={api}
      sessionId={state.sessionId ?? "sess-topic-1"}
      state={state}
      dispatch={dispatch}
      onBack={onBack}
      onSubmit={onSubmit}
      isSubmitting={isSubmitting}
      submitError={submitError}
    />
  );
}

describe("StepUpload", () => {
  it("renders PrivacyBanner above the upload dropzone and disables Primary CTA initially", () => {
    const api = createUploadApiMock();
    render(
      <StepUpload
        api={api}
        sessionId={null}
        uploadedFile={null}
        onSessionCreated={vi.fn()}
        onUploaded={vi.fn()}
        onNext={vi.fn()}
      />
    );

    expect(
      screen.getByRole("heading", { level: 1, name: "Tải tệp bài giảng" })
    ).toBeInTheDocument();

    const privacy = screen.getByLabelText("Thông tin quyền riêng tư");
    const chooseBtn = screen.getByRole("button", {
      name: /Chọn tệp từ máy tính/i,
    });

    // PrivacyBanner must appear before the upload dropzone in DOM order
    expect(
      privacy.compareDocumentPosition(chooseBtn) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();

    expect(screen.getByText("Local Whisper")).toBeInTheDocument();
    expect(screen.getByText(/\.mp3, \.wav, \.m4a, \.mp4/i)).toBeInTheDocument();
    expect(screen.getByText(/500 MB/i)).toBeInTheDocument();
    expect(screen.getByText(/Không giới hạn thời lượng/i)).toBeInTheDocument();
    expect(screen.queryByText(/120 phút/i)).not.toBeInTheDocument();

    const nextBtn = screen.getByRole("button", {
      name: /Tiếp tục chọn chủ đề/i,
    });
    expect(nextBtn).toBeDisabled();
  });

  it("lazily creates a session, reports upload progress, and enables Primary CTA after upload", async () => {
    let triggerProgress: ((info: UploadProgressInfo) => void) | undefined;
    let resolveUpload: ((res: FileUploadResponse) => void) | undefined;

    const api = createUploadApiMock({
      createSession: vi.fn().mockResolvedValue({ session_id: "sess-lazy-1" }),
      uploadAudioFile: vi.fn((_sid, _file, onProgress) => {
        triggerProgress = onProgress;
        return new Promise<FileUploadResponse>((resolve) => {
          resolveUpload = resolve;
        });
      }),
    });

    const onSessionCreated = vi.fn();
    const onUploaded = vi.fn();
    const onNext = vi.fn();

    const { container, rerender } = render(
      <StepUpload
        api={api}
        sessionId={null}
        uploadedFile={null}
        onSessionCreated={onSessionCreated}
        onUploaded={onUploaded}
        onNext={onNext}
      />
    );

    const fileInput = container.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;
    expect(fileInput).not.toBeNull();

    const audioFile = new File(["fake-audio-bytes"], "lecture-01.mp3", {
      type: "audio/mpeg",
    });

    fireEvent.change(fileInput, { target: { files: [audioFile] } });

    await waitFor(() => {
      expect(api.createSession).toHaveBeenCalledTimes(1);
      expect(onSessionCreated).toHaveBeenCalledWith("sess-lazy-1");
      expect(api.uploadAudioFile).toHaveBeenCalledWith(
        "sess-lazy-1",
        audioFile,
        expect.any(Function)
      );
    });

    // Simulate progress callback
    act(() => {
      triggerProgress?.({
        loaded: 3 * 1024 * 1024,
        total: 5 * 1024 * 1024,
        percent: 60,
      });
    });

    await waitFor(() => {
      const progressbar = screen.getByRole("progressbar");
      expect(progressbar).toHaveAttribute("aria-valuenow", "60");
      expect(screen.getByText(/60%/)).toBeInTheDocument();
      expect(screen.getByText(/3\.0 \/ 5\.0 MB/)).toBeInTheDocument();
    });

    expect(
      screen.getByRole("button", { name: /Tiếp tục chọn chủ đề/i })
    ).toBeDisabled();

    // Finish upload
    await act(async () => {
      resolveUpload?.({ duration: 125, filename: "lecture-01.mp3" });
    });

    await waitFor(() => {
      expect(onUploaded).toHaveBeenCalledWith({
        filename: "lecture-01.mp3",
        duration: 125,
        sizeBytes: audioFile.size,
      });
    });

    // Parent updates uploadedFile prop
    rerender(
      <StepUpload
        api={api}
        sessionId="sess-lazy-1"
        uploadedFile={{
          filename: "lecture-01.mp3",
          duration: 125,
          sizeBytes: audioFile.size,
        }}
        onSessionCreated={onSessionCreated}
        onUploaded={onUploaded}
        onNext={onNext}
      />
    );

    expect(screen.getByText("lecture-01.mp3")).toBeInTheDocument();
    expect(screen.getByText("02:05")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Đổi tệp khác/i })
    ).toBeInTheDocument();

    const nextBtn = screen.getByRole("button", {
      name: /Tiếp tục chọn chủ đề/i,
    });
    expect(nextBtn).toBeEnabled();

    const user = userEvent.setup();
    await user.click(nextBtn);
    expect(onNext).toHaveBeenCalledTimes(1);
  });

  it("reuses existing sessionId on drag-and-drop and formats hour-long duration", async () => {
    const api = createUploadApiMock({
      uploadAudioFile: vi.fn().mockResolvedValue({
        duration: 3665,
        filename: "dai-cuong.m4a",
      }),
    });
    const onSessionCreated = vi.fn();
    const onUploaded = vi.fn();

    const { rerender } = render(
      <StepUpload
        api={api}
        sessionId="sess-existing"
        uploadedFile={null}
        onSessionCreated={onSessionCreated}
        onUploaded={onUploaded}
        onNext={vi.fn()}
      />
    );

    const dropzone = screen
      .getByRole("button", { name: /Chọn tệp từ máy tính/i })
      .closest("[data-dropzone]");
    expect(dropzone).not.toBeNull();

    const droppedFile = new File(["audio"], "dai-cuong.m4a", {
      type: "audio/mp4",
    });

    fireEvent.dragOver(dropzone!, {
      dataTransfer: { files: [droppedFile] },
    });
    fireEvent.drop(dropzone!, {
      dataTransfer: { files: [droppedFile] },
    });

    await waitFor(() => {
      expect(api.createSession).not.toHaveBeenCalled();
      expect(api.uploadAudioFile).toHaveBeenCalledWith(
        "sess-existing",
        droppedFile,
        expect.any(Function)
      );
      expect(onUploaded).toHaveBeenCalledWith({
        filename: "dai-cuong.m4a",
        duration: 3665,
        sizeBytes: droppedFile.size,
      });
    });

    rerender(
      <StepUpload
        api={api}
        sessionId="sess-existing"
        uploadedFile={{
          filename: "dai-cuong.m4a",
          duration: 3665,
          sizeBytes: droppedFile.size,
        }}
        onSessionCreated={onSessionCreated}
        onUploaded={onUploaded}
        onNext={vi.fn()}
      />
    );

    expect(screen.getByText("01:01:05")).toBeInTheDocument();
  });

  it("renders ErrorAlert with message_vi and hint_vi on upload failure and retries last file", async () => {
    const uploadMock = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Tệp âm thanh vượt quá giới hạn 500 MB.",
          "Hãy nén hoặc cắt tệp trước khi tải lên lại.",
          413
        )
      )
      .mockResolvedValueOnce({
        duration: 90,
        filename: "retry-test.mp3",
      });

    const api = createUploadApiMock({
      createSession: vi.fn().mockResolvedValue({ session_id: "sess-retry-1" }),
      uploadAudioFile: uploadMock,
    });
    const onUploaded = vi.fn();

    const { container } = render(
      <StepUpload
        api={api}
        sessionId={null}
        uploadedFile={null}
        onSessionCreated={vi.fn()}
        onUploaded={onUploaded}
        onNext={vi.fn()}
      />
    );

    const fileInput = container.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;
    const file = new File(["bytes"], "retry-test.mp3", { type: "audio/mpeg" });

    fireEvent.change(fileInput, { target: { files: [file] } });

    await waitFor(() => {
      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent(
        "Tệp âm thanh vượt quá giới hạn 500 MB."
      );
      expect(alert).toHaveTextContent(
        "Hãy nén hoặc cắt tệp trước khi tải lên lại."
      );
    });

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Thử lại/i }));

    await waitFor(() => {
      expect(uploadMock).toHaveBeenCalledTimes(2);
      expect(api.createSession).toHaveBeenCalledTimes(1);
      expect(onUploaded).toHaveBeenCalledWith({
        filename: "retry-test.mp3",
        duration: 90,
        sizeBytes: file.size,
      });
    });
  });
});

describe("StepTopic", () => {
  it("enables Primary CTA immediately (topic optional), defaults keepOriginal to checked, and renders saved glossary chips", async () => {
    const api = createTopicApiMock();
    render(<StepTopicHarness api={api} />);

    expect(
      screen.getByRole("heading", { level: 1, name: "Chủ đề & Tùy chọn" })
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(api.getDomains).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/cntt/i)).toBeInTheDocument();
      expect(screen.getByText(/210 thuật ngữ/i)).toBeInTheDocument();
    });

    const keepOriginalCheckbox = screen.getByRole("checkbox", {
      name: /Giữ nguyên thuật ngữ gốc/i,
    });
    expect(keepOriginalCheckbox).toBeChecked();

    const primaryCta = screen.getByRole("button", {
      name: /Bắt đầu chuyển đổi/i,
    });
    expect(primaryCta).toBeEnabled();
    expect(screen.getAllByText("Không bắt buộc").length).toBeGreaterThanOrEqual(
      1
    );
    expect(screen.queryByText(/Wikipedia/i)).not.toBeInTheDocument();
    expect(
      screen.getByText(/Ngữ cảnh bài giảng \(không bắt buộc\)/i)
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Tiêu đề bài giảng/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Mô tả ngắn/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Diễn giả/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Công ty/i)).toBeInTheDocument();
    const slideInput = screen.getByLabelText(/Slide \/ Tài liệu/i);
    expect(slideInput).toHaveAttribute(
      "accept",
      ".pdf,.pptx,.docx,.txt,.md"
    );
  });

  it("does not mention Wikipedia when no saved domains exist", async () => {
    const api = createTopicApiMock({
      getDomains: vi.fn().mockResolvedValue({ domains: [] }),
    });
    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(api.getDomains).toHaveBeenCalledTimes(1);
    });

    expect(screen.queryByText(/Wikipedia/i)).not.toBeInTheDocument();
  });

  it("updates lecture metadata fields, uploads context doc, and handles Gỡ success vs failure (Review Focus #5)", async () => {
    const deleteMock = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Không thể gỡ tài liệu ngữ cảnh.",
          "Kiểm tra kết nối rồi thử lại.",
          500
        )
      )
      .mockResolvedValueOnce({ deleted: true });

    const api = createTopicApiMock({
      uploadContextDoc: vi
        .fn()
        .mockResolvedValue({ filename: "lecture-slides.pptx", char_count: 2480 }),
      deleteContextDoc: deleteMock,
    });
    const user = userEvent.setup();

    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(api.getDomains).toHaveBeenCalledTimes(1);
    });

    const titleInput = screen.getByLabelText(/Tiêu đề bài giảng/i);
    const descInput = screen.getByLabelText(/Mô tả ngắn/i);
    const speakerInput = screen.getByLabelText(/Diễn giả/i);
    const companyInput = screen.getByLabelText(/Công ty/i);

    await user.type(titleInput, "Kiến trúc Transformer");
    await user.type(descInput, "Self-attention và encoder-decoder");
    await user.type(speakerInput, "TS. Nguyễn Văn A");
    await user.type(companyInput, "Viện AI");

    expect(titleInput).toHaveValue("Kiến trúc Transformer");
    expect(descInput).toHaveValue("Self-attention và encoder-decoder");
    expect(speakerInput).toHaveValue("TS. Nguyễn Văn A");
    expect(companyInput).toHaveValue("Viện AI");

    const slideInput = screen.getByLabelText(
      /Slide \/ Tài liệu/i
    ) as HTMLInputElement;
    const slideFile = new File(["pptx-bytes"], "lecture-slides.pptx", {
      type: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    });

    fireEvent.change(slideInput, { target: { files: [slideFile] } });

    await waitFor(() => {
      expect(api.uploadContextDoc).toHaveBeenCalledWith(
        "sess-topic-1",
        slideFile
      );
      expect(screen.getByText("lecture-slides.pptx")).toBeInTheDocument();
      expect(screen.getByText(/2480 ký tự/i)).toBeInTheDocument();
    });

    // Click Gỡ -> first call fails: UI must keep contextDocInfo and display ErrorAlert
    await user.click(screen.getByRole("button", { name: /^Gỡ$/i }));

    await waitFor(() => {
      expect(deleteMock).toHaveBeenCalledWith("sess-topic-1");
      expect(
        screen.getByText("Không thể gỡ tài liệu ngữ cảnh.")
      ).toBeInTheDocument();
    });
    expect(screen.getByText("lecture-slides.pptx")).toBeInTheDocument();
    expect(screen.getByText(/2480 ký tự/i)).toBeInTheDocument();

    // Click Gỡ -> second call succeeds: UI clears contextDocInfo
    await user.click(screen.getByRole("button", { name: /^Gỡ$/i }));

    await waitFor(() => {
      expect(deleteMock).toHaveBeenCalledTimes(2);
      expect(screen.queryByText("lecture-slides.pptx")).not.toBeInTheDocument();
    });
  });

  it("renders ErrorAlert and retries when uploadContextDoc fails", async () => {
    const uploadMock = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Định dạng slide không được hỗ trợ.",
          "Hãy dùng .pdf, .pptx, .docx, .txt hoặc .md.",
          400
        )
      )
      .mockResolvedValueOnce({ filename: "notes.md", char_count: 320 });

    const api = createTopicApiMock({ uploadContextDoc: uploadMock });
    const user = userEvent.setup();

    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(api.getDomains).toHaveBeenCalledTimes(1);
    });

    const slideInput = screen.getByLabelText(
      /Slide \/ Tài liệu/i
    ) as HTMLInputElement;
    const docFile = new File(["# Notes"], "notes.md", { type: "text/markdown" });
    fireEvent.change(slideInput, { target: { files: [docFile] } });

    await waitFor(() => {
      expect(
        screen.getByText("Định dạng slide không được hỗ trợ.")
      ).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Thử tải lại/i }));

    await waitFor(() => {
      expect(uploadMock).toHaveBeenCalledTimes(2);
      expect(screen.getByText("notes.md")).toBeInTheDocument();
      expect(screen.getByText(/320 ký tự/i)).toBeInTheDocument();
    });
  });

  it("allows typing a custom topic, clicking saved domain chips to fill/toggle, and clearing topic", async () => {
    const api = createTopicApiMock();
    const onSubmit = vi.fn();
    const onBack = vi.fn();
    const user = userEvent.setup();

    render(
      <StepTopicHarness api={api} onBack={onBack} onSubmit={onSubmit} />
    );

    await waitFor(() => {
      expect(screen.getByText(/cntt/i)).toBeInTheDocument();
    });

    const topicInput = screen.getByLabelText(/Đề tài bài giảng/i);
    expect(topicInput).toHaveValue("");

    // Clicking saved domain chip fills input and toggles aria-pressed
    const cnttChip = screen.getByRole("button", { name: /cntt/i });
    await user.click(cnttChip);
    expect(topicInput).toHaveValue("cntt");
    expect(cnttChip).toHaveAttribute("aria-pressed", "true");

    // Clicking same chip again clears input
    await user.click(cnttChip);
    expect(topicInput).toHaveValue("");
    expect(cnttChip).toHaveAttribute("aria-pressed", "false");

    // Typing custom topic and clearing via X button
    await user.type(topicInput, "Kinh tế lượng");
    expect(topicInput).toHaveValue("Kinh tế lượng");

    await user.click(screen.getByRole("button", { name: "Xóa đề tài" }));
    expect(topicInput).toHaveValue("");

    // Submit works even with empty topic
    await user.click(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    );
    expect(onSubmit).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: /Quay lại/i }));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it("shows inline warning if getDomains fails while still allowing submission", async () => {
    const api = createTopicApiMock({
      getDomains: vi
        .fn()
        .mockRejectedValue(
          new ApiClientError(
            "Không thể tải danh sách lĩnh vực.",
            "Thử tải lại sau.",
            500
          )
        ),
    });

    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(
        screen.getByText(/Không thể tải danh sách lĩnh vực/i)
      ).toBeInTheDocument();
    });

    expect(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    ).toBeEnabled();
  });

  it("supports advanced options: read mode toggle and user terms upload", async () => {
    const api = createTopicApiMock();
    const user = userEvent.setup();

    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(api.getDomains).toHaveBeenCalledTimes(1);
    });

    const toggleBtn = screen.getByRole("button", { name: /Tùy chọn thêm/i });
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");

    // Reference doc slot is removed
    expect(screen.queryByLabelText(/Tài liệu tham khảo/i)).not.toBeInTheDocument();

    // User terms upload works
    const termsInput = screen.getByLabelText(
      /Danh sách thuật ngữ riêng/i
    ) as HTMLInputElement;
    expect(termsInput).toBeEnabled();

    const termsFile = new File(["term\nAPI"], "my-terms.csv", {
      type: "text/csv",
    });
    fireEvent.change(termsInput, { target: { files: [termsFile] } });

    await waitFor(() => {
      expect(api.uploadUserTerms).toHaveBeenCalledWith(
        "sess-topic-1",
        termsFile
      );
      expect(screen.getByText(/Đã nạp 14 thuật ngữ/i)).toBeInTheDocument();
    });

    // Switch read mode to verbatim
    const verbatimRadio = screen.getByRole("radio", { name: /Nguyên văn/i });
    expect(screen.getByRole("radio", { name: /Mượt mà/i })).toBeChecked();
    await user.click(verbatimRadio);
    expect(verbatimRadio).toBeChecked();

    // Collapsing shows badge count of configured optional items (2 mục: read_mode + user terms)
    await user.click(toggleBtn);
    expect(screen.getByText(/2 mục/i)).toBeInTheDocument();
  });

  it("renders message_vi and hint_vi on user terms and submit errors", async () => {
    const api = createTopicApiMock({
      uploadUserTerms: vi
        .fn()
        .mockRejectedValue(
          new ApiClientError(
            "Tệp thuật ngữ không hợp lệ.",
            "Vui lòng dùng tệp .csv hoặc .txt mã hóa UTF-8.",
            400
          )
        ),
    });

    const onSubmit = vi.fn();
    const user = userEvent.setup();

    render(
      <StepTopicHarness
        api={api}
        onSubmit={onSubmit}
        submitError={
          new ApiClientError(
            "Không thể khởi chạy phiên xử lý.",
            "Kiểm tra máy chủ rồi bấm thử lại.",
            500
          )
        }
      />
    );

    await waitFor(() => {
      expect(api.getDomains).toHaveBeenCalledTimes(1);
    });

    expect(
      screen.getByText("Không thể khởi chạy phiên xử lý.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Kiểm tra máy chủ rồi bấm thử lại.")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Tùy chọn thêm/i }));

    const termsInput = screen.getByLabelText(
      /Danh sách thuật ngữ riêng/i
    ) as HTMLInputElement;
    fireEvent.change(termsInput, {
      target: { files: [new File(["bad"], "bad.csv", { type: "text/csv" })] },
    });

    await waitFor(() => {
      expect(
        screen.getByText("Tệp thuật ngữ không hợp lệ.")
      ).toBeInTheDocument();
      expect(
        screen.getByText("Vui lòng dùng tệp .csv hoặc .txt mã hóa UTF-8.")
      ).toBeInTheDocument();
    });
  });

  it("disables submit button while context doc upload, removal, or terms upload is in flight", async () => {
    let resolveUpload!: (val: { filename: string; char_count: number }) => void;
    let resolveDelete!: (val: { deleted: boolean }) => void;
    let resolveTerms!: (val: { count: number }) => void;

    const uploadContextDoc = vi.fn(
      () =>
        new Promise<{ filename: string; char_count: number }>((res) => {
          resolveUpload = res;
        })
    );
    const deleteContextDoc = vi.fn(
      () =>
        new Promise<{ deleted: boolean }>((res) => {
          resolveDelete = res;
        })
    );
    const uploadUserTerms = vi.fn(
      () =>
        new Promise<{ count: number }>((res) => {
          resolveTerms = res;
        })
    );

    const api = createTopicApiMock({
      uploadContextDoc,
      deleteContextDoc,
      uploadUserTerms,
    });
    const user = userEvent.setup();

    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(api.getDomains).toHaveBeenCalledTimes(1);
    });

    const submitBtn = screen.getByRole("button", {
      name: /Bắt đầu chuyển đổi/i,
    });
    expect(submitBtn).toBeEnabled();

    // 1. Context doc upload in flight disables submit
    const slideInput = screen.getByLabelText(
      /Slide \/ Tài liệu/i
    ) as HTMLInputElement;
    fireEvent.change(slideInput, {
      target: {
        files: [new File(["slide"], "deck.txt", { type: "text/plain" })],
      },
    });
    await waitFor(() => {
      expect(submitBtn).toBeDisabled();
    });
    resolveUpload({ filename: "deck.txt", char_count: 100 });
    await waitFor(() => {
      expect(submitBtn).toBeEnabled();
    });

    // 2. Context doc removal in flight disables submit
    await user.click(screen.getByRole("button", { name: /^Gỡ$/i }));
    await waitFor(() => {
      expect(submitBtn).toBeDisabled();
    });
    resolveDelete({ deleted: true });
    await waitFor(() => {
      expect(submitBtn).toBeEnabled();
    });

    // 3. Terms upload in flight disables submit
    await user.click(screen.getByRole("button", { name: /Tùy chọn thêm/i }));
    const termsInput = screen.getByLabelText(
      /Danh sách thuật ngữ riêng/i
    ) as HTMLInputElement;
    fireEvent.change(termsInput, {
      target: {
        files: [new File(["term\nAPI"], "terms.csv", { type: "text/csv" })],
      },
    });
    await waitFor(() => {
      expect(submitBtn).toBeDisabled();
    });
    resolveTerms({ count: 1 });
    await waitFor(() => {
      expect(submitBtn).toBeEnabled();
    });
  });
});
