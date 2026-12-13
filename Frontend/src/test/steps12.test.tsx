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
    Pick<ApiClient, "getDomains" | "uploadUserTerms" | "uploadReferenceDoc">
  >
): Pick<ApiClient, "getDomains" | "uploadUserTerms" | "uploadReferenceDoc"> {
  return {
    getDomains: vi.fn().mockResolvedValue({
      domains: [
        { id: "cntt", name: "cntt", term_count: 210 },
        { id: "y_hoc", name: "Y học", term_count: 85 },
      ],
    }),
    uploadUserTerms: vi.fn().mockResolvedValue({ count: 14 }),
    uploadReferenceDoc: vi.fn().mockResolvedValue({ chars: 4200 }),
    ...overrides,
  };
}

interface StepTopicHarnessProps {
  api: Pick<ApiClient, "getDomains" | "uploadUserTerms" | "uploadReferenceDoc">;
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
    expect(screen.getByText(/120 phút/i)).toBeInTheDocument();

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
  it("disables Primary CTA initially, defaults keepOriginal to checked, and renders fetched domains", async () => {
    const api = createTopicApiMock();
    render(<StepTopicHarness api={api} />);

    expect(
      screen.getByRole("heading", { level: 1, name: "Chọn chủ đề & thuật ngữ" })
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
    expect(primaryCta).toBeDisabled();
    expect(
      screen.getByText(
        /Hãy chọn một lĩnh vực có sẵn, nhập đề tài mới hoặc chọn Bỏ qua để tiếp tục\./i
      )
    ).toBeInTheDocument();
  });

  it("auto-checks useTranscript and updates CTA to 'Chuẩn bị thuật ngữ' when choosing new topic", async () => {
    const api = createTopicApiMock();
    const user = userEvent.setup();
    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(screen.getByText(/cntt/i)).toBeInTheDocument();
    });

    const newTopicRadio = screen.getByRole("radio", {
      name: /Nhập đề tài mới/i,
    });
    await user.click(newTopicRadio);

    const transcriptCheckbox = screen.getByRole("checkbox", {
      name: /Phát hiện thuật ngữ từ chính bản ghi/i,
    });
    expect(transcriptCheckbox).toBeChecked();

    const wikiCheckbox = screen.getByRole("checkbox", {
      name: /Tra cứu thêm thuật ngữ trên Wikipedia theo đề tài/i,
    });
    expect(wikiCheckbox).toBeDisabled();
    expect(wikiCheckbox).not.toBeChecked();

    const primaryCta = screen.getByRole("button", {
      name: /Chuẩn bị thuật ngữ/i,
    });
    expect(primaryCta).toBeEnabled();

    const topicInput = screen.getByLabelText(/Tên đề tài/i);
    await user.type(topicInput, "Kinh tế vĩ mô");

    expect(wikiCheckbox).toBeEnabled();
    expect(wikiCheckbox).toBeChecked();
  });

  it("enables CTA with 'Bắt đầu chuyển đổi' when choosing Skip and supports existing domain + transcript option", async () => {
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

    // Choose Skip
    await user.click(screen.getByRole("radio", { name: /Bỏ qua chủ đề/i }));
    const runCta = screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i });
    expect(runCta).toBeEnabled();

    await user.click(runCta);
    expect(onSubmit).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: /Quay lại/i }));
    expect(onBack).toHaveBeenCalledTimes(1);

    // Choose Existing domain
    await user.click(
      screen.getByRole("radio", { name: /Chọn lĩnh vực có sẵn/i })
    );
    expect(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    ).toBeDisabled();

    await user.click(screen.getByRole("button", { name: /cntt/i }));
    expect(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    ).toBeEnabled();

    const existingTranscriptCheckbox = screen.getByRole("checkbox", {
      name: /Phát hiện thêm thuật ngữ từ chính bản ghi/i,
    });
    expect(existingTranscriptCheckbox).not.toBeChecked();

    await user.click(existingTranscriptCheckbox);
    expect(
      screen.getByRole("button", { name: /Chuẩn bị thuật ngữ/i })
    ).toBeEnabled();
  });

  it("shows inline warning if getDomains fails while still allowing Card 2 and Card 3", async () => {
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
    const user = userEvent.setup();

    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(
        screen.getByText(/Không thể tải danh sách lĩnh vực/i)
      ).toBeInTheDocument();
    });

    await user.click(screen.getByRole("radio", { name: /Bỏ qua chủ đề/i }));
    expect(
      screen.getByRole("button", { name: /Bắt đầu chuyển đổi/i })
    ).toBeEnabled();
  });

  it("gates reference doc upload on useTranscript while keeping user terms upload always enabled", async () => {
    const api = createTopicApiMock();
    const user = userEvent.setup();

    render(<StepTopicHarness api={api} />);

    await waitFor(() => {
      expect(api.getDomains).toHaveBeenCalledTimes(1);
    });

    // Pick Skip (useTranscript === false)
    await user.click(screen.getByRole("radio", { name: /Bỏ qua chủ đề/i }));

    // Open collapsible "Tùy chọn thêm"
    const toggleBtn = screen.getByRole("button", { name: /Tùy chọn thêm/i });
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");

    // Reference doc upload must be disabled when useTranscript is false
    expect(
      screen.getByText(
        /Chỉ dùng khi bật 'Phát hiện thuật ngữ từ chính bản ghi'/i
      )
    ).toBeInTheDocument();
    const docInput = screen.getByLabelText(
      /Tài liệu tham khảo/i
    ) as HTMLInputElement;
    expect(docInput).toBeDisabled();

    // User terms upload must work even in Skip mode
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

    // Switch to New Topic -> useTranscript becomes true -> doc upload enabled
    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
    expect(docInput).toBeEnabled();

    const refDocFile = new File(["slide text"], "slides.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(docInput, { target: { files: [refDocFile] } });

    await waitFor(() => {
      expect(api.uploadReferenceDoc).toHaveBeenCalledWith(
        "sess-topic-1",
        refDocFile
      );
      expect(screen.getByText(/Đã trích 4\.?200 ký tự|Đã trích 4200 ký tự/i)).toBeInTheDocument();
    });

    // Switch read mode to verbatim
    const verbatimRadio = screen.getByRole("radio", { name: /Nguyên văn/i });
    expect(screen.getByRole("radio", { name: /Mượt mà/i })).toBeChecked();
    await user.click(verbatimRadio);
    expect(verbatimRadio).toBeChecked();

    // Collapsing shows badge count of configured optional items (3 mục: read_mode + user terms + ref doc)
    await user.click(toggleBtn);
    expect(screen.getByText(/3 mục/i)).toBeInTheDocument();
  });

  it("renders message_vi and hint_vi on user terms, reference doc, and submit errors", async () => {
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
      uploadReferenceDoc: vi
        .fn()
        .mockRejectedValue(
          new ApiClientError(
            "Tài liệu tham khảo vượt quá 20 MB.",
            "Hãy chọn tệp nhỏ hơn hoặc rút gọn nội dung.",
            413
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

    // Submit error is rendered
    expect(
      screen.getByText("Không thể khởi chạy phiên xử lý.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Kiểm tra máy chủ rồi bấm thử lại.")
    ).toBeInTheDocument();

    // Enable new_topic so both terms and doc uploads are active
    await user.click(screen.getByRole("radio", { name: /Nhập đề tài mới/i }));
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

    const docInput = screen.getByLabelText(
      /Tài liệu tham khảo/i
    ) as HTMLInputElement;
    fireEvent.change(docInput, {
      target: {
        files: [new File(["big"], "big.pdf", { type: "application/pdf" })],
      },
    });

    await waitFor(() => {
      expect(
        screen.getByText("Tài liệu tham khảo vượt quá 20 MB.")
      ).toBeInTheDocument();
      expect(
        screen.getByText("Hãy chọn tệp nhỏ hơn hoặc rút gọn nội dung.")
      ).toBeInTheDocument();
    });
  });
});
