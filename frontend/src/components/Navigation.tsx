import { Activity, Film, Play, SlidersHorizontal } from "lucide-react";
import { motion } from "motion/react";
import { SPRING_DEFAULT } from "../lib/motion";
import type { TabId } from "../lib/types";

interface NavigationProps {
  activeTab: TabId;
  onSelectTab: (tab: TabId) => void;
  activeCount: number;
}

const TABS: Array<{ id: TabId; label: string; icon: typeof Film }> = [
  { id: "library", label: "Library", icon: Film },
  { id: "activity", label: "Activity", icon: Activity },
  { id: "settings", label: "Settings", icon: SlidersHorizontal },
];

export function Navigation({
  activeTab,
  onSelectTab,
  activeCount,
}: NavigationProps) {
  return (
    <>
      {/* Desktop Top Navigation */}
      <header className="hidden md:block fixed top-0 inset-x-0 z-40 glass-chrome border-b border-[var(--glass-border)]">
        <div className="max-w-7xl mx-auto px-6 h-16 flex items-center justify-between gap-4">
          <button
            type="button"
            onClick={() => onSelectTab("library")}
            className="interactive-press flex items-center gap-2.5 text-[var(--color-ink)] rounded-xl px-1.5 py-1"
            aria-label="Watch home"
          >
            <span className="w-8 h-8 rounded-full bg-[#191C24] border border-[var(--glass-highlight)] flex items-center justify-center">
              <Play className="w-3.5 h-3.5 fill-current text-[var(--color-accent)] translate-x-[0.5px]" />
            </span>
            <span className="text-[17px] font-semibold tracking-[-0.02em]">
              Watch
            </span>
          </button>

          <nav
            aria-label="Primary"
            className="flex items-center gap-1 p-1 rounded-full bg-white/[0.04] border border-[var(--glass-border)]"
          >
            {TABS.map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => onSelectTab(tab.id)}
                  aria-current={isActive ? "page" : undefined}
                  className={`relative interactive-press flex items-center gap-2 px-4 py-1.5 rounded-full text-[14px] font-medium transition-colors ${
                    isActive
                      ? "text-[var(--color-ink)]"
                      : "text-[var(--color-ink-secondary)] hover-text"
                  }`}
                >
                  {isActive && (
                    <motion.span
                      layoutId="desktop-nav-pill"
                      transition={SPRING_DEFAULT}
                      className="absolute inset-0 rounded-full bg-white/[0.12] border border-white/[0.14]"
                    />
                  )}
                  <Icon className="relative z-10 w-4 h-4" />
                  <span className="relative z-10">{tab.label}</span>
                  {tab.id === "activity" && activeCount > 0 && (
                    <span
                      aria-label={`${activeCount} active items`}
                      className="relative z-10 min-w-[18px] h-[18px] px-1.5 rounded-full bg-[var(--color-accent)] text-[11px] font-semibold text-white flex items-center justify-center tabular-nums"
                    >
                      {activeCount}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          <div className="w-24 flex justify-end">
            <span className="text-[12px] text-[var(--color-ink-tertiary)] tabular-nums">
              {activeCount > 0 ? `${activeCount} live` : "Idle"}
            </span>
          </div>
        </div>
      </header>

      {/* Mobile Translucent Bottom Tab Bar */}
      <nav
        aria-label="Primary"
        className="md:hidden fixed bottom-0 inset-x-0 z-40 glass-chrome-strong border-t border-[var(--glass-border)] px-3 pt-1.5 pb-[max(0.5rem,env(safe-area-inset-bottom,0px))]"
      >
        <div className="grid grid-cols-3 gap-1 max-w-md mx-auto">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onSelectTab(tab.id)}
                aria-current={isActive ? "page" : undefined}
                className={`relative interactive-press min-h-[46px] flex flex-col items-center justify-center gap-0.5 rounded-2xl px-2 py-1 ${
                  isActive
                    ? "text-[var(--color-accent)]"
                    : "text-[var(--color-ink-secondary)]"
                }`}
              >
                <span className="relative">
                  <Icon className="w-[21px] h-[21px]" strokeWidth={isActive ? 2.2 : 1.8} />
                  {tab.id === "activity" && activeCount > 0 && (
                    <span
                      aria-hidden="true"
                      className="absolute -top-1 -right-2 min-w-[16px] h-[16px] px-1 rounded-full bg-[var(--color-accent)] text-[10px] font-semibold text-white flex items-center justify-center tabular-nums"
                    >
                      {activeCount}
                    </span>
                  )}
                </span>
                <span className="text-[11px] font-medium tracking-[0.01em]">
                  {tab.label}
                </span>
              </button>
            );
          })}
        </div>
      </nav>
    </>
  );
}
