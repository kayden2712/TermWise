/**
 * Kiểu dữ liệu TypeScript khớp 1-1 với Backend/api_schemas.py và trạng thái Wizard Task 15b.
 */

export interface ErrorResponse {
  message_vi: string;
  hint_vi: string;
}

export interface DomainItem {
  id: string;
  name: string;
  term_count: number;
}

export interface DomainsResponse {
  domains: DomainItem[];
}

export interface SessionCreateResponse {
  session_id: string;
}

export interface FileUploadResponse {
  duration: number;
  filename: string;
}

export interface TermsUploadResponse {
  count: number;
}

export interface DocUploadResponse {
  chars: number;
}

export interface PrepareRequest {
  topic: string | null;
  use_wiki: boolean;
  use_transcript: boolean;
}

export interface JobQueuedResponse {
  status: string;
  session_id: string;
}

export type TermSource = "builtin" | "user" | "wiki" | "asr_raw" | "doc" | string;

export interface TermDTO {
  term: string;
  variants: string[];
  keep_english: boolean;
  vi_equivalent: string | null;
  source: TermSource;
  source_title: string | null;
  source_page: string | null;
  retrieved_at: string | null;
  score: number | null;
}

export interface VariantEvidenceDTO {
  variant: string;
  segment_id: number;
  sentence: string;
  replaced: string;
  match_count: number;
}

export interface CandidateDTO {
  term: TermDTO;
  evidence: VariantEvidenceDTO[];
  status: string;
  flags: string[];
}

export interface CandidatesResponse {
  candidates: CandidateDTO[];
  warnings: string[];
}

export interface SaveGlossaryRequest {
  domain: string;
  approved_terms: TermDTO[];
}

export interface SaveGlossaryResponse {
  domain: string;
  saved_count: number;
  filename: string;
}

export type ReadMode = "smooth" | "verbatim";

export interface RunRequest {
  domain: string | null;
  skip: boolean;
  keep_original: boolean;
  approved_terms: TermDTO[];
  read_mode: ReadMode;
}

export type JobState = "idle" | "queued" | "running" | "done" | "error";
export type JobType = "prepare" | "run" | null;

export interface StatusResponse {
  stage: string;
  progress: number;
  error: ErrorResponse | null;
  state: JobState;
  job_type: JobType;
}

export interface WordDTO {
  start: number;
  end: number;
  text: string;
}

export interface SegmentDTO {
  id: number;
  start: number;
  end: number;
  text: string;
  words: WordDTO[] | null;
}

export interface ParagraphDTO {
  start: number;
  end: number;
  text: string;
}

export interface ReplacementDTO {
  segment_id: number;
  original: string;
  replaced: string;
  score: number;
}

export interface SectionDTO {
  start: number;
  title: string;
  note: string;
  detail: string;
}

export interface SummaryDTO {
  overall: string;
  sections: SectionDTO[];
  keywords: string[];
  questions: string[];
  warnings: string[];
}

export type DownloadFormat = "srt" | "vtt" | "txt" | "docx";

export interface ResultResponse {
  raw: SegmentDTO[];
  processed: SegmentDTO[];
  paragraphs: ParagraphDTO[];
  replacements: ReplacementDTO[];
  summary: SummaryDTO;
  warnings: string[];
  duration: number;
  files: DownloadFormat[];
  rtf: Record<string, number>;
}

export interface EditsRequest {
  segments: SegmentDTO[];
  paragraphs: ParagraphDTO[];
}

export interface EditsResponse {
  segments: SegmentDTO[];
  paragraphs: ParagraphDTO[];
  updated: boolean;
}

export interface DeleteSessionResponse {
  deleted: boolean;
  session_id: string;
}

export interface UploadProgressInfo {
  loaded: number;
  total: number;
  percent: number;
}

export interface ApiClient {
  getDomains: (signal?: AbortSignal) => Promise<DomainsResponse>;
  createSession: () => Promise<SessionCreateResponse>;
  uploadAudioFile: (
    sessionId: string,
    file: File,
    onProgress?: (info: UploadProgressInfo) => void
  ) => Promise<FileUploadResponse>;
  uploadUserTerms: (sessionId: string, file: File) => Promise<TermsUploadResponse>;
  uploadReferenceDoc: (sessionId: string, file: File) => Promise<DocUploadResponse>;
  startPrepare: (sessionId: string, body: PrepareRequest) => Promise<JobQueuedResponse>;
  getCandidates: (sessionId: string, signal?: AbortSignal) => Promise<CandidatesResponse>;
  saveGlossary: (sessionId: string, body: SaveGlossaryRequest) => Promise<SaveGlossaryResponse>;
  startRun: (sessionId: string, body: RunRequest) => Promise<JobQueuedResponse>;
  getStatus: (sessionId: string, signal?: AbortSignal) => Promise<StatusResponse>;
  getResult: (sessionId: string, signal?: AbortSignal) => Promise<ResultResponse>;
  updateEdits: (sessionId: string, body: EditsRequest) => Promise<EditsResponse>;
  deleteSession: (sessionId: string) => Promise<DeleteSessionResponse>;
  getAudioUrl: (sessionId: string) => string;
  getDownloadUrl: (sessionId: string, format: DownloadFormat) => string;
}

export type WizardStep = 1 | 2 | 3 | 4 | 5;
export type TopicMode = "existing" | "new_topic" | "skip" | null;
export type SourceFilter = "all" | "wiki" | "asr_raw" | "doc";

export interface EditableCandidate {
  id: string;
  candidate: CandidateDTO;
  selected: boolean;
  variants: string[];
  removedVariants: string[];
  keepEnglish: boolean;
}

export interface WizardCompletePayload {
  sessionId: string;
  result: ResultResponse;
  filename?: string;
}

export interface WizardState {
  step: WizardStep;
  sessionId: string | null;

  // Step 1: Upload
  uploadedFile: {
    filename: string;
    duration: number;
    sizeBytes: number;
  } | null;

  // Step 2: Topic & Options
  topicMode: TopicMode;
  selectedDomain: string | null;
  newTopic: string;
  useWiki: boolean;
  useTranscript: boolean;
  keepOriginal: boolean;
  readMode: ReadMode;
  userTermsInfo: { filename: string; count: number } | null;
  referenceDocInfo: { filename: string; chars: number } | null;

  // Flow metadata
  usedPrepare: boolean;

  // Step 4: Candidates
  candidates: EditableCandidate[];
  candidateWarnings: string[];
  saveGlossaryEnabled: boolean;
  glossaryDomainName: string;

  // Step 5: Conversion Result
  lastRunRequest: RunRequest | null;
  result: ResultResponse | null;
}
