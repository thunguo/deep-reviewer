"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "motion/react";
import { Tooltip as RadixTooltip } from "radix-ui";
import { ToastViewport } from "@astryxdesign/core/Toast";
import { Toaster } from "sonner";
import { useState, type ReactNode } from "react";
import { I18nProvider } from "@/lib/i18n";
import { ThemeModeProvider } from "@/lib/theme-mode";

export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 10_000,
            retry: false,
          },
        },
      })
  );

  return (
    <QueryClientProvider client={queryClient}>
      <I18nProvider>
        <ThemeModeProvider>
          <MotionConfig reducedMotion="user">
            <RadixTooltip.Provider delayDuration={240}>
              <ToastViewport position="bottomEnd" maxVisible={3}>
                {children}
              </ToastViewport>
              <Toaster
                position="bottom-right"
                toastOptions={{
                  style: {
                    background: "var(--popover)",
                    color: "var(--popover-foreground)",
                    border: "1px solid var(--border-strong)",
                    fontSize: "12.5px",
                  },
                }}
              />
            </RadixTooltip.Provider>
          </MotionConfig>
        </ThemeModeProvider>
      </I18nProvider>
    </QueryClientProvider>
  );
}
