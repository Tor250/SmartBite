"use client";
import { useEffect } from "react";
import { api } from "./api";
import { afterVisiblePaint } from "./presentation";

export default function RecipePresented({ receipt, token, elementId }: { receipt?: string | null; token?: string; elementId: string }) {
  useEffect(() => {
    if (!receipt || !/^[A-Za-z0-9_-]{43}$/.test(receipt) || !("IntersectionObserver" in window)) return;
    const element = document.getElementById(elementId);
    if (!element) return;
    let inViewport = false, changed = () => {};
    const observer = new IntersectionObserver((entries) => {
      inViewport = entries.some((entry) => entry.isIntersecting && entry.intersectionRatio > 0);
      changed();
    });
    const cancel = afterVisiblePaint({
      isVisible: () => document.visibilityState === "visible" && inViewport,
      requestFrame: (callback) => window.requestAnimationFrame(callback),
      cancelFrame: (id) => window.cancelAnimationFrame(id),
      onVisibility: (callback) => {
        changed = callback;
        document.addEventListener("visibilitychange", callback);
        return () => document.removeEventListener("visibilitychange", callback);
      },
    }, () => api<void>("/api/analytics/recipe-presented", { method: "POST", body: JSON.stringify({ receipt }) }, token));
    observer.observe(element);
    return () => { cancel(); observer.disconnect(); };
  }, [receipt, token, elementId]);
  return null;
}
