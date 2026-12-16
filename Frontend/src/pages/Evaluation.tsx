import { useRef, useState, type KeyboardEvent } from "react";
import { BarChart3, ClipboardCheck, Layers } from "lucide-react";
import { apiClient } from "../api/client";
import type { ApiClient } from "../api/types";
import { EvalExperimentsTab } from "../components/EvalExperimentsTab";
import { EvalSingleTab } from "../components/EvalSingleTab";

export interface EvaluationProps {
  api?: ApiClient;
  initialSessionId?: string | null;
  initialFilename?: string | null;
}

type EvalTab = "single" | "experiments";

export function Evaluation({
  api,
  initialSessionId = null,
  initialFilename = null,
}: EvaluationProps) {
  const resolvedApi = api ?? apiClient;
  const [activeTab, setActiveTab] = useState<EvalTab>("single");
  const tabRefs = useRef<Record<EvalTab, HTMLButtonElement | null>>({
    single: null,
    experiments: null,
  });

  const tabItems: Array<{
    id: EvalTab;
    label: string;
    icon: typeof ClipboardCheck;
  }> = [
    { id: "single", label: "Chấm trực tiếp", icon: ClipboardCheck },
    { id: "experiments", label: "So sánh C0–C5", icon: Layers },
  ];

  const activateTab = (tabId: EvalTab) => {
    setActiveTab(tabId);
    tabRefs.current[tabId]?.focus();
  };

  const handleTabKeyDown = (
    e: KeyboardEvent<HTMLButtonElement>,
    idx: number
  ) => {
    const lastIdx = tabItems.length - 1;
    let nextIdx: number | null = null;
    if (e.key === "ArrowRight") {
      nextIdx = idx === lastIdx ? 0 : idx + 1;
    } else if (e.key === "ArrowLeft") {
      nextIdx = idx === 0 ? lastIdx : idx - 1;
    } else if (e.key === "Home") {
      nextIdx = 0;
    } else if (e.key === "End") {
      nextIdx = lastIdx;
    }
    if (nextIdx === null) return;
    e.preventDefault();
    activateTab(tabItems[nextIdx].id);
  };

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 font-sans text-on-surface">
      {/* Header strip */}
      <section
        aria-label="Tổng quan trang đánh giá"
        className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-card-border bg-card-surface p-5 sm:p-6"
      >
        <div className="flex min-w-0 items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-amber-border bg-amber-tint text-primary">
            <BarChart3 className="h-5 w-5" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h1 className="text-lg font-semibold tracking-tight text-on-surface sm:text-xl">
              Đánh giá &amp; Đối chiếu chất lượng
            </h1>
            <p className="text-xs text-on-surface-variant sm:text-sm">
              Chấm điểm đa tầng L2–L5 cho phiên hiện tại hoặc đối chiếu thực nghiệm C0–C5.
            </p>
          </div>
        </div>
      </section>

      {/* Underline Workspace Tabs */}
      <div
        role="tablist"
        aria-label="Chế độ đánh giá"
        className="flex flex-wrap items-center gap-4 border-b border-card-border"
      >
        {tabItems.map((tab, idx) => {
          const Icon = tab.icon;
          const isSelected = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              ref={(el) => {
                tabRefs.current[tab.id] = el;
              }}
              id={`eval-tab-${tab.id}`}
              role="tab"
              type="button"
              tabIndex={isSelected ? 0 : -1}
              aria-selected={isSelected}
              aria-controls={`eval-panel-${tab.id}`}
              onClick={() => setActiveTab(tab.id)}
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
              className={`inline-flex items-center gap-1.5 border-b-2 px-2 py-2.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                isSelected
                  ? "border-primary text-on-surface"
                  : "border-transparent text-on-surface-variant hover:text-on-surface"
              }`}
            >
              <Icon
                className={`h-4 w-4 shrink-0 ${
                  isSelected ? "text-primary" : "text-on-surface-variant"
                }`}
                aria-hidden="true"
              />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* Tab Panels */}
      {activeTab === "single" && (
        <div
          id="eval-panel-single"
          role="tabpanel"
          aria-labelledby="eval-tab-single"
        >
          <EvalSingleTab
            api={resolvedApi}
            initialSessionId={initialSessionId}
            initialFilename={initialFilename}
          />
        </div>
      )}

      {activeTab === "experiments" && (
        <div
          id="eval-panel-experiments"
          role="tabpanel"
          aria-labelledby="eval-tab-experiments"
        >
          <EvalExperimentsTab api={resolvedApi} />
        </div>
      )}
    </div>
  );
}
