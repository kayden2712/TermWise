import { useCallback, useState } from "react";
import { AudioLines, BarChart3, Check, ChevronRight } from "lucide-react";
import { apiClient } from "./api/client";
import type { ApiClient, WizardCompletePayload } from "./api/types";
import { Evaluation } from "./pages/Evaluation";
import { Review } from "./pages/Review";
import { Wizard } from "./pages/Wizard";

export interface AppProps {
  api?: ApiClient;
  pollIntervalMs?: number;
}

type AppView = "convert" | "eval";

interface EvalPrefill {
  sessionId: string;
  filename?: string;
}

export function App({ api = apiClient, pollIntervalMs }: AppProps = {}) {
  const [activeView, setActiveView] = useState<AppView>("convert");
  const [reviewSession, setReviewSession] =
    useState<WizardCompletePayload | null>(null);
  const [evalPrefill, setEvalPrefill] = useState<EvalPrefill | null>(null);

  const handleOpenReview = useCallback((payload: WizardCompletePayload) => {
    setReviewSession(payload);
  }, []);

  const handleCloseReview = useCallback(() => {
    const closedSessionId = reviewSession?.sessionId;
    setReviewSession(null);
    if (closedSessionId) {
      setEvalPrefill((curr) =>
        curr?.sessionId === closedSessionId ? null : curr
      );
    }
  }, [reviewSession?.sessionId]);

  const handleEvaluateSession = useCallback(
    (sessionId: string, filename: string) => {
      setEvalPrefill({
        sessionId,
        filename: filename.trim().length > 0 ? filename : undefined,
      });
      setActiveView("eval");
    },
    []
  );

  const modeSwitcher = (
    <nav
      aria-label="Chuyển chế độ làm việc"
      className="inline-flex items-center rounded-lg border border-card-border bg-canvas-bg p-0.5"
    >
      <button
        type="button"
        aria-pressed={activeView === "convert"}
        onClick={() => setActiveView("convert")}
        className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary sm:text-sm ${
          activeView === "convert"
            ? "bg-primary text-on-primary shadow-sm"
            : "text-on-surface-variant hover:text-on-surface"
        }`}
      >
        Chuyển đổi
      </button>
      <button
        type="button"
        aria-pressed={activeView === "eval"}
        onClick={() => setActiveView("eval")}
        className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary sm:text-sm ${
          activeView === "eval"
            ? "bg-primary text-on-primary shadow-sm"
            : "text-on-surface-variant hover:text-on-surface"
        }`}
      >
        Đánh giá
      </button>
    </nav>
  );

  return (
    <>
      <div
        hidden={activeView === "eval"}
        aria-hidden={activeView === "eval" || undefined}
        className={activeView === "eval" ? "hidden" : undefined}
      >
        {reviewSession ? (
          <div className="flex min-h-dvh flex-col bg-canvas-bg font-sans text-on-surface">
            <a
              href="#main-content"
              className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-on-primary focus:shadow-md"
            >
              Chuyển đến nội dung chính
            </a>

            {/* Stitch Dark Studio Review Header */}
            <header className="sticky top-0 z-30 border-b border-card-border bg-surface">
              <div className="mx-auto flex h-16 w-full max-w-7xl items-center justify-between gap-4 px-4 sm:px-6">
                <div className="flex shrink-0 items-center gap-2.5">
                  <span
                    aria-hidden="true"
                    className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary text-on-primary"
                  >
                    <AudioLines className="h-4.5 w-4.5" />
                  </span>
                  <p className="font-sans text-lg font-semibold tracking-tight text-on-surface">
                    Termwise
                  </p>
                </div>

                <nav
                  aria-label="Tiến trình xử lý bài giảng"
                  className="hidden items-center gap-2 lg:flex"
                >
                  {["Tải tệp", "Chủ đề & Tùy chọn", "Chuyển đổi"].map((label) => (
                    <div key={label} className="flex items-center gap-2">
                      <div className="flex items-center gap-1.5 rounded-full px-2.5 py-1">
                        <span className="flex h-5 w-5 items-center justify-center rounded-full border border-amber-border bg-amber-tint text-on-amber-tint">
                          <Check className="h-3 w-3" aria-hidden="true" />
                        </span>
                        <span className="text-xs font-medium text-on-amber-tint">
                          {label}
                        </span>
                      </div>
                      <ChevronRight
                        className="h-3.5 w-3.5 text-outline"
                        aria-hidden="true"
                      />
                    </div>
                  ))}
                  <div
                    aria-current="step"
                    className="flex items-center gap-1.5 rounded-full border border-amber-border bg-amber-tint px-2.5 py-1"
                  >
                    <span className="flex h-5 w-5 items-center justify-center rounded-full bg-primary font-mono text-xs font-semibold text-on-primary tabular-nums">
                      4
                    </span>
                    <span className="text-xs font-medium text-on-amber-tint">
                      Review Studio
                    </span>
                  </div>
                </nav>

                <div className="flex shrink-0 items-center gap-2.5">
                  {modeSwitcher}
                  <span className="hidden rounded-md border border-card-border bg-surface-elevated px-2.5 py-1 font-mono text-xs text-on-surface-variant sm:inline-flex">
                    Review Studio
                  </span>
                </div>
              </div>
            </header>

            <main
              id={activeView === "convert" ? "main-content" : undefined}
              className="mx-auto flex w-full max-w-7xl flex-1 flex-col px-4 py-6 pb-12 sm:px-6"
            >
              <Review
                api={api}
                sessionId={reviewSession.sessionId}
                filename={reviewSession.filename}
                initialResult={reviewSession.result}
                onEndSession={handleCloseReview}
                onEvaluateSession={handleEvaluateSession}
              />
            </main>
          </div>
        ) : (
          <Wizard
            api={api}
            pollIntervalMs={pollIntervalMs}
            onComplete={handleOpenReview}
            headerNav={modeSwitcher}
            mainId={activeView === "convert" ? "main-content" : undefined}
          />
        )}
      </div>

      {activeView === "eval" && (
        <div className="flex min-h-dvh flex-col bg-canvas-bg font-sans text-on-surface">
          <a
            href="#main-content"
            className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-on-primary focus:shadow-md"
          >
            Chuyển đến nội dung chính
          </a>

          {/* Stitch Dark Studio Evaluation Header */}
          <header className="sticky top-0 z-30 border-b border-card-border bg-surface">
            <div className="mx-auto flex h-16 w-full max-w-7xl items-center justify-between gap-4 px-4 sm:px-6">
              <div className="flex shrink-0 items-center gap-2.5">
                <span
                  aria-hidden="true"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary text-on-primary"
                >
                  <AudioLines className="h-4.5 w-4.5" />
                </span>
                <p className="font-sans text-lg font-semibold tracking-tight text-on-surface">
                  Termwise
                </p>
              </div>

              <div className="flex shrink-0 items-center gap-2.5">
                {modeSwitcher}
                <span className="hidden items-center gap-1.5 rounded-md border border-amber-border bg-amber-tint px-2.5 py-1 font-mono text-xs text-on-amber-tint sm:inline-flex">
                  <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Evaluation</span>
                </span>
              </div>
            </div>
          </header>

          <main
            id="main-content"
            className="mx-auto flex w-full max-w-7xl flex-1 flex-col px-4 py-6 pb-12 sm:px-6"
          >
            <Evaluation
              key={evalPrefill?.sessionId ?? "manual"}
              api={api}
              initialSessionId={evalPrefill?.sessionId ?? null}
              initialFilename={evalPrefill?.filename ?? null}
            />
          </main>
        </div>
      )}
    </>
  );
}
