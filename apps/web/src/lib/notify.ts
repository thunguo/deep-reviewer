"use client";

import { createElement, useCallback, useMemo } from "react";
import { useToast } from "@astryxdesign/core/Toast";

export interface NotifyOptions {
  description?: string;
  uniqueID?: string;
  duration?: number;
}

export interface NotifyApi {
  success: (message: string, options?: NotifyOptions) => void;
  info: (message: string, options?: NotifyOptions) => void;
  error: (message: string, options?: NotifyOptions) => void;
}

/**
 * Unified Astryx-native notification hook backed by @astryxdesign/core/Toast.
 * Renders cleanly inside root <ToastViewport> and auto-promotes above Dialogs.
 */
export function useNotify(): NotifyApi {
  const showToast = useToast();

  const renderBody = useCallback((message: string, description?: string) => {
    if (!description) return message;
    return createElement(
      "div",
      { className: "space-y-0.5" },
      createElement("div", { className: "font-medium" }, message),
      createElement("div", { className: "text-xs opacity-80" }, description)
    );
  }, []);

  const success = useCallback(
    (message: string, options?: NotifyOptions) => {
      showToast({
        type: "info",
        body: renderBody(message, options?.description),
        isAutoHide: true,
        autoHideDuration: options?.duration ?? 3600,
        uniqueID: options?.uniqueID,
      });
    },
    [showToast, renderBody]
  );

  const info = useCallback(
    (message: string, options?: NotifyOptions) => {
      showToast({
        type: "info",
        body: renderBody(message, options?.description),
        isAutoHide: true,
        autoHideDuration: options?.duration ?? 4000,
        uniqueID: options?.uniqueID,
      });
    },
    [showToast, renderBody]
  );

  const error = useCallback(
    (message: string, options?: NotifyOptions) => {
      showToast({
        type: "error",
        body: renderBody(message, options?.description),
        isAutoHide: true,
        autoHideDuration: options?.duration ?? 6000,
        uniqueID: options?.uniqueID,
      });
    },
    [showToast, renderBody]
  );

  return useMemo(() => ({ success, info, error }), [success, info, error]);
}
