/**
 * Kiểu dữ liệu TypeScript khớp 1-1 với Backend/api_schemas.py và trạng thái Wizard 3 bước.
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

export interface ContextDocUploadResponse {
  filename: string;
  char_count: number;
}

export interface DeleteContextDocResponse {
  deleted: boolean;
}

export interface JobQueuedResponse {
  status: string;
  session_id: string;
}

export type ReadMode = "smooth" | "verbatim";

export interface RunRequest {
  topic: string | null;
  title?: string | null;
  description?: string | null;
  speaker?: string | null;
  company?: string | null;
  keep_original: boolean;
  read_mode: ReadMode;
}

export type JobState = "idle" | "queued" | "running" | "done" | "error";
export type JobType = "run" | null;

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
  probability?: number | null;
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

export interface DetectedTopicDTO {
  domain_slug: string;
  domain_label: string;
  topic_summary: string;
  subtopics: string[];
}

export interface SuspiciousItemDTO {
  segment_id: number;
  text: string;
  start: number;
  end: number;
  reason: string;
  confidence?: number | null;
}

export interface TermCorrectionSuggestionDTO {
  original: string;
  replacement: string;
  keep_english: boolean;
  occurrences: number;
}

export interface SaveGlossaryTermItem {
  original?: string | null;
  term: string;
  keep_english?: boolean;
}

export interface SaveGlossaryTermsRequest {
  terms: SaveGlossaryTermItem[];
}

export interface SaveGlossaryTermsResponse {
  domain: string;
  saved_count: number;
  total_terms: number;
}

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
  detected_topic?: DetectedTopicDTO | null;
  suspicious?: SuspiciousItemDTO[];
  glossary_stats?: Record<string, number>;
}

export interface EditsRequest {
  segments: SegmentDTO[];
  paragraphs: ParagraphDTO[];
}

export interface EditsResponse {
  segments: SegmentDTO[];
  paragraphs: ParagraphDTO[];
  updated: boolean;
  suggested_terms?: TermCorrectionSuggestionDTO[];
  suggested_domain?: string;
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

export interface EvalTocItemDTO {
  start: number;
  title: string;
}

export interface EvalScoreRequest {
  session_id?: string | null;
  hyp_text?: string | null;
  hyp_subtitle?: string | null;
  hyp_summary?: string | null;
  hyp_toc?: EvalTocItemDTO[] | null;
  ref_text?: string | null;
  ref_subtitle?: string | null;
  ref_terms_csv?: string | null;
  ref_summary?: string | null;
  ref_toc?: EvalTocItemDTO[] | null;
}

export interface EvalTermGroupMetrics {
  wrong: number;
  precision: number;
  recall: number;
  f1: number;
  tp: number;
  fp: number;
  fn: number;
}

export interface EvalMissingTerm {
  term: string;
  expected: number;
  actual: number;
  split: string | null;
  found_variants: string[];
}

export interface EvalExtraTerm {
  term: string;
  expected: number;
  actual: number;
  split: string | null;
}

export interface EvalTermDetails {
  mode: "count" | "presence";
  overall: EvalTermGroupMetrics;
  system: EvalTermGroupMetrics | null;
  hidden: EvalTermGroupMetrics | null;
  missing_terms: EvalMissingTerm[];
  extra_terms: EvalExtraTerm[];
}

export type EvalTimingStatus = "good" | "pass" | "fail";

export interface EvalTimingSegment {
  index: number;
  ref_start: number;
  ref_end: number;
  hyp_start: number;
  hyp_end: number;
  drift_s: number;
  status: EvalTimingStatus;
  ref_text: string;
  hyp_text: string;
}

export interface EvalTimingDetails {
  avg_error_s: number;
  max_error_s: number;
  within_0_2s_ratio: number;
  within_0_5s_ratio: number;
  num_segments: number;
  status: EvalTimingStatus;
  segments: EvalTimingSegment[];
}

export interface EvalRougeScores {
  rouge1: number;
  rougeL: number;
}

export interface EvalTocMatch {
  ref_index: number;
  hyp_index: number;
  ref_start: number;
  hyp_start: number;
  time_error_s: number;
  ref_title: string;
  hyp_title: string;
  title_rouge1: number;
  title_rougeL: number;
}

export interface EvalTocMetrics {
  ref_count: number;
  hyp_count: number;
  avg_time_error_s: number | null;
  title_rouge1: number;
  title_rougeL: number;
  matches: EvalTocMatch[];
}

export interface EvalSummaryMetrics {
  overall_rouge: EvalRougeScores | null;
  toc: EvalTocMetrics | null;
}

export interface EvalScoreMeta {
  source: "session" | "manual";
  session_id: string | null;
  evaluated_at: string;
}

export interface EvalScoreResponse {
  wer: number | null;
  terms: EvalTermDetails | null;
  timing: EvalTimingDetails | null;
  summary: EvalSummaryMetrics | null;
  label_warnings: string[];
  meta: EvalScoreMeta;
}

export interface ExperimentRunSummary {
  run_id: string;
  created_at: string | null;
  split: string | null;
  num_items: number | null;
  configs: string[];
}

export interface ExperimentsListResponse {
  runs: ExperimentRunSummary[];
}

export interface ExperimentSummaryRow {
  config: string;
  num_items: number;
  wer: number;
  term_wrong: number;
  term_precision: number;
  term_recall: number;
  term_f1: number;
  timing_error_s: number;
  rouge1: number;
  rougeL: number;
  rtf_total: number;
  rtf_asr_raw: number;
  estimated_cost_usd: number;
}

export interface ExperimentItemResult {
  id: string;
  domain: string;
  topic: string | null;
  duration_s: number;
  glossary_term_count: number;
  glossary_sources: string[];
  wer: number;
  term_wrong: number;
  term_precision: number;
  term_recall: number;
  term_f1: number;
  timing_error_s: number;
  rouge1: number;
  rougeL: number;
  rtf: Record<string, number>;
  rtf_total: number;
  rtf_asr_raw: number;
  estimated_cost_usd: number;
  warnings: string[];
}

export interface ExperimentMetadata {
  split?: string;
  num_items?: number;
  configs?: string[];
  seed?: number;
  models?: {
    asr_backend?: string;
    asr_model?: string;
    llm_model?: string;
  };
  created_at?: string;
  c5_note?: string;
  total_estimated_cost_usd?: number;
  total_llm_calls?: number;
  total_prompt_tokens_est?: number;
  total_completion_tokens_est?: number;
  [key: string]: unknown;
}

export interface ExperimentResultsPayload {
  metadata: ExperimentMetadata;
  summary_rows: ExperimentSummaryRow[];
  items?: Record<string, ExperimentItemResult[]>;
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
  uploadContextDoc?: (
    sessionId: string,
    file: File
  ) => Promise<ContextDocUploadResponse>;
  deleteContextDoc?: (sessionId: string) => Promise<DeleteContextDocResponse>;
  startRun: (sessionId: string, body: RunRequest) => Promise<JobQueuedResponse>;
  getStatus: (sessionId: string, signal?: AbortSignal) => Promise<StatusResponse>;
  getResult: (sessionId: string, signal?: AbortSignal) => Promise<ResultResponse>;
  updateEdits: (sessionId: string, body: EditsRequest) => Promise<EditsResponse>;
  saveGlossaryTerms?: (
    domain: string,
    body: SaveGlossaryTermsRequest
  ) => Promise<SaveGlossaryTermsResponse>;
  deleteSession: (sessionId: string) => Promise<DeleteSessionResponse>;
  getAudioUrl: (sessionId: string) => string;
  getDownloadUrl: (sessionId: string, format: DownloadFormat) => string;
  scoreEvaluation?: (body: EvalScoreRequest) => Promise<EvalScoreResponse>;
  listExperiments?: (signal?: AbortSignal) => Promise<ExperimentsListResponse>;
  getExperimentRun?: (
    runId: string,
    signal?: AbortSignal
  ) => Promise<ExperimentResultsPayload>;
}

export type WizardStep = 1 | 2 | 3;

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
  topic: string;
  title: string;
  description: string;
  speaker: string;
  company: string;
  keepOriginal: boolean;
  readMode: ReadMode;
  userTermsInfo: { filename: string; count: number } | null;
  contextDocInfo: { filename: string; char_count: number } | null;

  // Step 3: Conversion Result
  lastRunRequest: RunRequest | null;
  result: ResultResponse | null;
}
