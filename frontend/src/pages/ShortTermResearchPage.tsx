import { Sparkles, Swords } from "lucide-react";
import { useSearchParams } from "react-router-dom";

import { cn } from "@/lib/utils";
import { AiFupanPage } from "@/pages/AiFupanPage";
import { HighRelayPage } from "@/pages/HighRelayPage";

type ResearchTab = "ai" | "high-relay";

const RESEARCH_TABS = [
  { value: "ai", label: "AI 短线推荐", icon: Sparkles },
  { value: "high-relay", label: "高位接力", icon: Swords },
] as const;

// 高位接力子页签深链值(?view=quiz 等)；AI 短线推荐默认页签用 ?date=YYYY-MM-DD 定位报告
const LINE_VIEWS: Partial<Record<ResearchTab, string[]>> = {
  ai: ["report", "ledger", "trace"],
  "high-relay": ["live", "quiz", "backtest", "ledger", "guide"],
};

export function ShortTermResearchPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const raw = searchParams.get("research");
  // 2026-12-29 一接二(j12)与断板反包(fanbao)下线：/short-term 默认落地 AI 短线推荐，仅保留高位接力。
  // 旧书签（research=overview/j12/fanbao/erbo 等）一律无 404 回落 AI 短线推荐。
  const activeTab: ResearchTab = raw === "high-relay" ? "high-relay" : "ai";

  const applyParams = (tab: ResearchTab, nextView?: string) => {
    const next = new URLSearchParams(searchParams);
    if (tab === "ai") next.delete("research");
    else next.set("research", tab);
    next.delete("date");
    const allowed = LINE_VIEWS[tab];
    if (nextView && allowed?.includes(nextView)) next.set("view", nextView);
    else next.delete("view");
    setSearchParams(next, { replace: true });
  };

  return (
    <div className="min-w-0">
      <nav className="mb-3 flex h-11 items-end gap-6 overflow-x-auto border-b" role="tablist" aria-label="短线研究类型">
        {RESEARCH_TABS.map((tab) => {
          const Icon = tab.icon;
          const active = activeTab === tab.value;
          return (
            <button
              key={tab.value}
              id={`research-tab-${tab.value}`}
              type="button"
              role="tab"
              aria-selected={active}
              aria-controls={`research-panel-${tab.value}`}
              className={cn(
                "flex h-11 shrink-0 items-center gap-2 border-b-2 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
                active
                  ? "border-primary font-semibold text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground",
              )}
              onClick={() => applyParams(tab.value)}
            >
              <Icon size={15} />
              {tab.label}
            </button>
          );
        })}
      </nav>
      <div
        id={`research-panel-${activeTab}`}
        role="tabpanel"
        aria-labelledby={`research-tab-${activeTab}`}
      >
        {activeTab === "ai" ? <AiFupanPage /> : <HighRelayPage />}
      </div>
    </div>
  );
}
