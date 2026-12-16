// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { ApiClientError } from "../api/client";
import type {
  ApiClient,
  DomainItem,
  ErrorResponse,
  UploadProgressInfo,
} from "../api/types";
import { useWizardState } from "../hooks/useWizardState";
import { StepUpload } from "../components/StepUpload";
import { StepTopic } from "../components/StepTopic";

function makeAudioFile(name = "bai-giang-tuan-1.mp3", sizeBytes = 4 * 1024 * 1024): File {
  const file = new File(["audio-content"], name, { type: "audio/mpeg" });
  Object.defineProperty(file, "size", { value: sizeBytes });
  return file;
}

const SAMPLE_DOMAINS: DomainItem[] = [
  { id: "cntt", name: "cntt", term_count: 210 },
  { id: "y-khoa", name: "y-khoa", term_count: 145 },
];

interface StepTopicHarnessProps {
  client: Pick<ApiClient, "getDomains" | "uploadUserTerms" | "uploadReferenceDoc">;
  onBack?: () => void;
  onSubmit?: () => void;
  submitError?: ErrorResponse | null;
  isSubmitting?: boolean;
}

function StepTopicHarness({
  client,
  onBack = vi.fn(),
  onSubmit = vi.fn(),
  submitError = null,
  isSubmitting = false,
}: StepTopicHarnessProps) {
  const { state, dispatch } = useWizardState();

  return (
    <StepTopic
      sessionId="sess-topic-1"
      topicMode={state.topicMode}
      selectedDomain={state.selectedDomain}
      newTopic={state.newTopic}
      useWiki={state.useWiki}
      useTranscript={state.useTranscript}
      keepOriginal={state.keepOriginal}
      readMode={state.readMode}
      userTermsInfo={state.userTermsInfo}
      referenceDocInfo={state.referenceDocInfo}
      isSubmitting={isSubmitting}
      submitError={submitError}
      client={client}
      onTopicModeChange={(mode) => dispatch({ type: "SET_TOPIC_MODE", mode })}
      onSelectedDomainChange={(domain) =>
        dispatch({ type: "SET_SELECTED_DOMAIN", domain })
      }
      onNewTopicChange={(topic) => dispatch({ type: "SET_NEW_TOPIC", topic })}
      onUseWikiChange={(value) => dispatch({ type: "SET_USE_WIKI", value })}
      onUseTranscriptChange={(value) =>
        dispatch({ type: "SET_USE_TRANSCRIPT", value })
      }
      onKeepOriginalChange={(value) =>
        dispatch({ type: "SET_KEEP_ORIGINAL", value })
      }
      onReadModeChange={(mode) => dispatch({ type: "SET_READ_MODE", mode })}
      onUserTermsUploaded={(info) =>
        dispatch({ type: "SET_USER_TERMS_INFO", info })
      }
      onReferenceDocUploaded={(info) =>
        dispatch({ type: "SET_REFERENCE_DOC_INFO", info })
      }
      onBack={onBack}
      onSubmit={onSubmit}
    />
  );
}

describe("StepUpload (Bước 1)", () => {
  it("renders PrivacyBanner above the upload dropzone and disables Next initially", () => {
    const client = {
      createSession: vi.fn(),
      uploadAudioFile: vi.fn(),
    };

    render(
      <StepUpload
        sessionId={null}
        uploadedFile={null}
        client={client}
        onSessionCreated={vi.fn()}
        onFileUploaded={vi.fn()}
        onNext={vi.fn()}
      />
    );

    const privacyBanner = screen.getByRole("region", {
      name: /thông tin quyền riêng tư/i,
    });
    const pickButton = screen.getByRole("button", {
      name: /chọn tệp từ máy tính/i,
    });

    const position = privacyBanner.compareDocumentPosition(pickButton);
    expect(position & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const nextButton = screen.getByRole("button", {
      name: /tiếp tục chọn chủ đề/i,
    });
    expect(nextButton).toBeDisabled();
    expect(screen.getByText(/\.mp3/i)).toBeInTheDocument();
    expect(screen.getByText(/500 MB/i)).toBeInTheDocument();
  });

  it("lazily creates session, displays XHR upload progress, formatted duration, and enables Next", async () => {
    const user = userEvent.setup();
    const onNext = vi.fn();
    let resolveUpload!: (val: { duration: number; filename: string }) => void;
    let capturedProgress: ((info: UploadProgressInfo) => void) | undefined;

    const client = {
      createSession: vi.fn().mockResolvedValue({ session_id: "sess-abc" }),
      uploadAudioFile: vi.fn(
        (
          _sid: string,
          _file: File,
          onProgress?: (info: UploadProgressInfo) => void
        ) => {
          capturedProgress = onProgress;
          return new Promise<{ duration: number; filename: string }>((resolve) => {
            resolveUpload = resolve;
          });
        }
      ),
    };

    function UploadHarness() {
      const [sessionId, setSessionId] = useState<string | null>(null);
      const [uploadedFile, setUploadedFile] = useState<{
        filename: string;
        duration: number;
        sizeBytes: number;
      } | null>(null);

      return (
        <StepUpload
          sessionId={sessionId}
          uploadedFile={uploadedFile}
          client={client}
          onSessionCreated={setSessionId}
          onFileUploaded={setUploadedFile}
          onNext={onNext}
        />
      );
    }

    render(<UploadHarness />);

    const fileInput = document.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;
    expect(fileInput).not.toBeNull();

    const audioFile = makeAudioFile("lecture-ml-01.mp3", 10 * 1024 * 1024);
    fireEvent.change(fileInput, { target: { files: [audioFile] } });

    await waitFor(() => {
      expect(client.createSession).toHaveBeenCalledTimes(1);
      expect(client.uploadAudioFile).toHaveBeenCalledWith(
        "sess-abc",
        audioFile,
        expect.any(Function)
      );
    });

    // Emit XHR progress event
    act(() => {
      capturedProgress?.({
        loaded: 6 * 1024 * 1024,
        total: 10 * 1024 * 1024,
        percent: 60,
      });
    });

    const progressBar = await screen.findByRole("progressbar");
    expect(progressBar).toHaveAttribute("aria-valuenow", "60");
    expect(screen.getByText(/60%/)).toBeInTheDocument();
    expect(screen.getByText(/6\.0 MB/i)).toBeInTheDocument();
    expect(screen.getByText(/10\.0 MB/i)).toBeInTheDocument();

    // Next button remains disabled while uploading
    expect(
      screen.getByRole("button", { name: /tiếp tục chọn chủ đề/i })
    ).toBeDisabled();

    // Complete upload
    await act(async () => {
      resolveUpload({ duration: 3725, filename: "lecture-ml-01.mp3" });
    });

    expect(await screen.findByText("lecture-ml-01.mp3")).toBeInTheDocument();
    expect(screen.getByText("01:02:05")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /đổi tệp khác/i })
    ).toBeInTheDocument();

    const nextButton = screen.getByRole("button", {
      name: /tiếp tục chọn chủ đề/i,
    });
    expect(nextButton).toBeEnabled();
    await user.click(nextButton);
    expect(onNext).toHaveBeenCalledTimes(1);
  });

  it("shows message_vi and hint_vi on upload error and retries uploading the last selected file", async () => {
    const user = userEvent.setup();
    const onSessionCreated = vi.fn();
    const onFileUploaded = vi.fn();

    const client = {
      createSession: vi.fn().mockResolvedValue({ session_id: "sess-retry-1" }),
      uploadAudioFile: vi
        .fn()
        .mockRejectedValueOnce(
          new ApiClientError(
            "Tệp âm thanh bị hỏng hoặc không đọc được.",
            "Hãy kiểm tra lại định dạng .mp3, .wav, .m4a, .mp4 và thử lại.",
            400
          )
        )
        .mockResolvedValueOnce({
          duration: 185,
          filename: "bai-giang.mp3",
        }),
    };

    render(
      <StepUpload
        sessionId={null}
        uploadedFile={null}
        client={client}
        onSessionCreated={onSessionCreated}
        onFileUploaded={onFileUploaded}
        onNext={vi.fn()}
      />
    );

    const fileInput = document.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;
    const file = makeAudioFile("bai-giang.mp3", 2 * 1024 * 1024);
    fireEvent.change(fileInput, { target: { files: [file] } });

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Tệp âm thanh bị hỏng hoặc không đọc được.");
    expect(alert).toHaveTextContent(
      "Hãy kiểm tra lại định dạng .mp3, .wav, .m4a, .mp4 và thử lại."
    );

    const retryButton = screen.getByRole("button", { name: /thử lại/i });
    await user.click(retryButton);

    await waitFor(() => {
      expect(client.uploadAudioFile).toHaveBeenCalledTimes(2);
      expect(onFileUploaded).toHaveBeenCalledWith({
        filename: "bai-giang.mp3",
        duration: 185,
        sizeBytes: 2 * 1024 * 1024,
      });
    });

    // Session was already created on first attempt, so retry reuses it
    expect(client.createSession).toHaveBeenCalledTimes(1);
  });

  it("supports drag-and-drop upload and reuses existing sessionId without calling createSession", async () => {
    const onSessionCreated = vi.fn();
    const onFileUploaded = vi.fn();
    const client = {
      createSession: vi.fn(),
      uploadAudioFile: vi.fn().mockResolvedValue({
        duration: 95,
        filename: "dropped-lecture.wav",
      }),
    };

    render(
      <StepUpload
        sessionId="existing-sess-99"
        uploadedFile={null}
        client={client}
        onSessionCreated={onSessionCreated}
        onFileUploaded={onFileUploaded}
        onNext={vi.fn()}
      />
    );

    const dropText = screen.getByText(/kéo thả tệp bài giảng vào đây/i);
    const dropzone = dropText.closest("div") as HTMLElement;
    const droppedFile = makeAudioFile("dropped-lecture.wav", 3 * 1024 * 1024);

    fireEvent.dragOver(dropzone, { dataTransfer: { files: [droppedFile] } });
    expect(
      screen.getByText(/thả tệp vào đây để bắt đầu tải lên/i)
    ).toBeInTheDocument();

    fireEvent.drop(dropzone, { dataTransfer: { files: [droppedFile] } });

    await waitFor(() => {
      expect(client.uploadAudioFile).toHaveBeenCalledWith(
        "existing-sess-99",
        droppedFile,
        expect.any(Function)
      );
      expect(onFileUploaded).toHaveBeenCalledWith({
        filename: "dropped-lecture.wav",
        duration: 95,
        sizeBytes: 3 * 1024 * 1024,
      });
    });
    expect(client.createSession).not.toHaveBeenCalled();
    expect(onSessionCreated).not.toHaveBeenCalled();
  });

  it("ignores late upload completion and errors if sessionId resets to null mid-upload", async () => {
    let resolveUpload!: (val: { duration: number; filename: string }) => void;
    let rejectUpload!: (err: unknown) => void;
    const onFileUploaded = vi.fn();

    const client = {
      createSession: vi.fn(),
      uploadAudioFile: vi
        .fn()
        .mockImplementationOnce(
          () =>
            new Promise<{ duration: number; filename: string }>((resolve) => {
              resolveUpload = resolve;
            })
        )
        .mockImplementationOnce(
          () =>
            new Promise<{ duration: number; filename: string }>(
              (_resolve, reject) => {
                rejectUpload = reject;
              }
            )
        ),
    };

    const { rerender } = render(
      <StepUpload
        sessionId="sess-live-1"
        uploadedFile={null}
        client={client}
        onSessionCreated={vi.fn()}
        onFileUploaded={onFileUploaded}
        onNext={vi.fn()}
      />
    );

    const fileInput = document.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;
    const file1 = makeAudioFile("lecture-1.mp3", 2 * 1024 * 1024);
    fireEvent.change(fileInput, { target: { files: [file1] } });

    expect(await screen.findByRole("progressbar")).toBeInTheDocument();

    // Session resets mid-upload
    rerender(
      <StepUpload
        sessionId={null}
        uploadedFile={null}
        client={client}
        onSessionCreated={vi.fn()}
        onFileUploaded={onFileUploaded}
        onNext={vi.fn()}
      />
    );

    await act(async () => {
      resolveUpload({ duration: 120, filename: "lecture-1.mp3" });
    });

    expect(onFileUploaded).not.toHaveBeenCalled();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();

    // Also guard late error after session reset
    rerender(
      <StepUpload
        sessionId="sess-live-2"
        uploadedFile={null}
        client={client}
        onSessionCreated={vi.fn()}
        onFileUploaded={onFileUploaded}
        onNext={vi.fn()}
      />
    );

    const file2 = makeAudioFile("lecture-2.mp3", 2 * 1024 * 1024);
    fireEvent.change(fileInput, { target: { files: [file2] } });
    expect(await screen.findByRole("progressbar")).toBeInTheDocument();

    rerender(
      <StepUpload
        sessionId={null}
        uploadedFile={null}
        client={client}
        onSessionCreated={vi.fn()}
        onFileUploaded={onFileUploaded}
        onNext={vi.fn()}
      />
    );

    await act(async () => {
      rejectUpload(
        new ApiClientError("Lỗi tải lên muộn.", "Không nên hiển thị.", 500)
      );
    });

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("StepTopic (Bước 2)", () => {
  function makeMockTopicClient(
    overrides?: Partial<
      Pick<ApiClient, "getDomains" | "uploadUserTerms" | "uploadReferenceDoc">
    >
  ) {
    return {
      getDomains: vi.fn().mockResolvedValue({ domains: SAMPLE_DOMAINS }),
      uploadUserTerms: vi.fn().mockResolvedValue({ count: 14 }),
      uploadReferenceDoc: vi.fn().mockResolvedValue({ chars: 4280 }),
      ...overrides,
    };
  }

  it("disables primary CTA initially and checks keep_original by default", async () => {
    const client = makeMockTopicClient();
    render(<StepTopicHarness client={client} />);

    const keepOriginalCheckbox = screen.getByRole("checkbox", {
      name: /giữ nguyên thuật ngữ gốc/i,
    });
    expect(keepOriginalCheckbox).toBeChecked();

    const submitButton = screen.getByRole("button", {
      name: /bắt đầu chuyển đổi/i,
    });
    expect(submitButton).toBeDisabled();
    expect(
      screen.getByText(/chọn một lĩnh vực có sẵn, nhập đề tài mới hoặc chọn bỏ qua/i)
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(client.getDomains).toHaveBeenCalledTimes(1);
    });
  });

  it("lists domains for existing mode, enables direct conversion, and switches CTA when manual use_transcript is enabled", async () => {
    const user = userEvent.setup();
    const client = makeMockTopicClient();
    render(<StepTopicHarness client={client} />);

    // Select Card 1: existing domain
    await user.click(
      screen.getByRole("radio", { name: /chọn lĩnh vực có sẵn/i })
    );

    const cnttButton = await screen.findByRole("button", { name: /cntt/i });
    expect(cnttButton).toHaveTextContent("210 thuật ngữ");

    // Still disabled before picking a specific domain
    expect(
      screen.getByRole("button", { name: /bắt đầu chuyển đổi/i })
    ).toBeDisabled();

    await user.click(cnttButton);

    // Direct conversion enabled without prepare
    const startButton = screen.getByRole("button", {
      name: /bắt đầu chuyển đổi/i,
    });
    expect(startButton).toBeEnabled();

    // Optional manual use_transcript checkbox starts unchecked
    const transcriptCheckbox = screen.getByRole("checkbox", {
      name: /phát hiện thêm thuật ngữ từ chính bản ghi/i,
    });
    expect(transcriptCheckbox).not.toBeChecked();

    // Checking it switches CTA to prepare flow
    await user.click(transcriptCheckbox);
    expect(transcriptCheckbox).toBeChecked();
    expect(
      screen.getByRole("button", { name: /chuẩn bị thuật ngữ/i })
    ).toBeEnabled();
  });

  it("auto-enables use_transcript on new_topic card and disables wiki checkbox when topic input is empty", async () => {
    const user = userEvent.setup();
    const client = makeMockTopicClient();
    render(<StepTopicHarness client={client} />);

    await user.click(screen.getByRole("radio", { name: /nhập đề tài mới/i }));

    const transcriptCheckbox = screen.getByRole("checkbox", {
      name: /phát hiện thuật ngữ từ chính bản ghi/i,
    });
    expect(transcriptCheckbox).toBeChecked();

    const wikiCheckbox = screen.getByRole("checkbox", {
      name: /tra cứu thêm thuật ngữ trên wikipedia/i,
    });
    expect(wikiCheckbox).toBeDisabled();

    // Primary CTA is enabled with "Chuẩn bị thuật ngữ" because use_transcript is true
    expect(
      screen.getByRole("button", { name: /chuẩn bị thuật ngữ/i })
    ).toBeEnabled();

    // Typing a topic enables the wiki checkbox
    const topicInput = screen.getByPlaceholderText(/kinh tế vĩ mô/i);
    await user.type(topicInput, "Kinh tế vĩ mô");
    expect(wikiCheckbox).toBeEnabled();
    expect(wikiCheckbox).toBeChecked();

    // Unchecking BOTH useTranscript and useWiki disables the primary CTA even with a non-empty topic
    await user.click(transcriptCheckbox);
    await user.click(wikiCheckbox);
    expect(transcriptCheckbox).not.toBeChecked();
    expect(wikiCheckbox).not.toBeChecked();

    expect(
      screen.getByRole("button", { name: /bắt đầu chuyển đổi/i })
    ).toBeDisabled();

    // Re-checking wiki re-enables the CTA
    await user.click(wikiCheckbox);
    expect(
      screen.getByRole("button", { name: /chuẩn bị thuật ngữ/i })
    ).toBeEnabled();
  });

  it("enables direct conversion when choosing skip card", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    const client = makeMockTopicClient();
    render(<StepTopicHarness client={client} onSubmit={onSubmit} />);

    await user.click(screen.getByRole("radio", { name: /bỏ qua chủ đề/i }));

    const startButton = screen.getByRole("button", {
      name: /bắt đầu chuyển đổi/i,
    });
    expect(startButton).toBeEnabled();
    await user.click(startButton);
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("manages collapsible advanced options: read_mode, always-enabled /terms, gated /doc, and Vietnamese errors", async () => {
    const user = userEvent.setup();
    const client = makeMockTopicClient({
      uploadUserTerms: vi
        .fn()
        .mockRejectedValueOnce(
          new ApiClientError(
            "Tệp thuật ngữ không đúng định dạng UTF-8.",
            "Hãy lưu tệp .csv hoặc .txt với mã hóa UTF-8 rồi tải lại.",
            400
          )
        )
        .mockResolvedValueOnce({ count: 18 }),
      uploadReferenceDoc: vi
        .fn()
        .mockRejectedValueOnce(
          new ApiClientError(
            "Không trích được văn bản từ tệp PDF.",
            "PDF có thể là ảnh quét; hãy chuyển sang .txt hoặc .md.",
            400
          )
        )
        .mockResolvedValueOnce({ chars: 5120 }),
    });

    render(<StepTopicHarness client={client} />);

    // Select skip mode (use_transcript = false)
    await user.click(screen.getByRole("radio", { name: /bỏ qua chủ đề/i }));

    const toggleAdvanced = screen.getByRole("button", {
      name: /tùy chọn thêm/i,
    });
    expect(toggleAdvanced).toHaveAttribute("aria-expanded", "false");

    await user.click(toggleAdvanced);
    expect(toggleAdvanced).toHaveAttribute("aria-expanded", "true");

    // Read mode radios
    const smoothRadio = screen.getByRole("radio", { name: /mượt mà/i });
    const verbatimRadio = screen.getByRole("radio", { name: /nguyên văn/i });
    expect(smoothRadio).toBeChecked();
    await user.click(verbatimRadio);
    expect(verbatimRadio).toBeChecked();

    // /terms upload is ALWAYS enabled even in skip mode
    const termsInput = screen.getByLabelText(
      /tải danh sách thuật ngữ riêng/i
    ) as HTMLInputElement;
    expect(termsInput).toBeEnabled();

    const termsFile = new File(["API,ây pi ai"], "custom-terms.csv", {
      type: "text/csv",
    });
    fireEvent.change(termsInput, { target: { files: [termsFile] } });

    // Error shows message_vi and hint_vi
    const termsAlert = await screen.findByRole("alert");
    expect(termsAlert).toHaveTextContent(
      "Tệp thuật ngữ không đúng định dạng UTF-8."
    );
    expect(termsAlert).toHaveTextContent(
      "Hãy lưu tệp .csv hoặc .txt với mã hóa UTF-8 rồi tải lại."
    );

    // Upload again succeeds
    fireEvent.change(termsInput, { target: { files: [termsFile] } });
    expect(await screen.findByText(/18 thuật ngữ đã nạp/i)).toBeInTheDocument();

    // /doc upload is DISABLED when use_transcript is false, with clear Vietnamese hint
    const docInput = screen.getByLabelText(
      /tải tài liệu tham khảo/i
    ) as HTMLInputElement;
    expect(docInput).toBeDisabled();
    expect(
      screen.getByText(/chỉ dùng khi bật 'phát hiện thuật ngữ từ chính bản ghi'/i)
    ).toBeInTheDocument();

    // Switch to new_topic (auto-enables use_transcript = true)
    await user.click(screen.getByRole("radio", { name: /nhập đề tài mới/i }));
    expect(docInput).toBeEnabled();

    // Test /doc error (scanned PDF) then success
    const pdfFile = new File(["%PDF-1.4"], "slides.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(docInput, { target: { files: [pdfFile] } });

    const docAlert = await screen.findByRole("alert");
    expect(docAlert).toHaveTextContent("Không trích được văn bản từ tệp PDF.");
    expect(docAlert).toHaveTextContent(
      "PDF có thể là ảnh quét; hãy chuyển sang .txt hoặc .md."
    );

    fireEvent.change(docInput, { target: { files: [pdfFile] } });
    expect(await screen.findByText(/5\.?120 ký tự đã trích|5,120 ký tự đã trích|5120 ký tự đã trích/i)).toBeInTheDocument();

    // Badge shows configured count (read_mode verbatim + terms + doc = 3)
    expect(screen.getByText(/đã cấu hình 3 mục/i)).toBeInTheDocument();
  });

  it("shows a calm non-blocking Vietnamese notice when fetching domains fails while allowing skip/new_topic", async () => {
    const user = userEvent.setup();
    const client = makeMockTopicClient({
      getDomains: vi
        .fn()
        .mockRejectedValue(
          new ApiClientError(
            "Không tải được danh sách lĩnh vực.",
            "Kiểm tra lại dịch vụ backend.",
            500
          )
        ),
    });

    render(<StepTopicHarness client={client} />);

    expect(
      await screen.findByText(/không tải được danh sách lĩnh vực/i)
    ).toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: /bỏ qua chủ đề/i }));
    expect(
      screen.getByRole("button", { name: /bắt đầu chuyển đổi/i })
    ).toBeEnabled();
  });
});
