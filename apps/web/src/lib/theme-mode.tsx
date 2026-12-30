"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useState,
  type ReactNode,
} from "react";
import { Theme } from "@astryxdesign/core/theme";
import { defaultThemeSlug, themes } from "@/astryx-themes";

export const THEME_STORAGE_KEY = "deepreviewer_theme";

interface ThemeModeContextValue {
  darkTheme: boolean;
  setDarkTheme: (dark: boolean) => void;
  toggleTheme: () => void;
}

const ThemeModeContext = createContext<ThemeModeContextValue>({
  darkTheme: true,
  setDarkTheme: () => {},
  toggleTheme: () => {},
});

function readStoredDarkTheme(): boolean {
  if (typeof window === "undefined") return true;
  try {
    return window.localStorage.getItem(THEME_STORAGE_KEY) !== "light";
  } catch {
    return true;
  }
}

export function ThemeModeProvider({ children }: { children: ReactNode }) {
  // Match SSR default on initial hydration pass so React cleanly re-renders
  // Astryx <Theme mode="light"|"dark"> attributes with zero hydration drift.
  const [darkTheme, setDarkThemeState] = useState<boolean>(true);
  const [hydrated, setHydrated] = useState<boolean>(false);

  const applyDomTheme = useCallback((isDark: boolean) => {
    if (typeof document === "undefined") return;
    const root = document.documentElement;
    root.classList.toggle("light-theme", !isDark);
  }, []);

  useLayoutEffect(() => {
    const initial = readStoredDarkTheme();
    setDarkThemeState(initial);
    applyDomTheme(initial);
    setHydrated(true);
  }, [applyDomTheme]);

  useEffect(() => {
    if (!hydrated) return;
    applyDomTheme(darkTheme);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, darkTheme ? "dark" : "light");
    } catch {
      // ignore storage errors
    }
  }, [darkTheme, hydrated, applyDomTheme]);

  const setDarkTheme = useCallback((dark: boolean) => {
    setDarkThemeState(dark);
  }, []);

  const toggleTheme = useCallback(() => {
    setDarkThemeState((prev) => !prev);
  }, []);

  return (
    <ThemeModeContext.Provider value={{ darkTheme, setDarkTheme, toggleTheme }}>
      <Theme theme={themes[defaultThemeSlug]} mode={darkTheme ? "dark" : "light"}>
        {children}
      </Theme>
    </ThemeModeContext.Provider>
  );
}

export function useThemeMode(): ThemeModeContextValue {
  return useContext(ThemeModeContext);
}
