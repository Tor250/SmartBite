"use client";

import { CSSProperties, FormEvent, useEffect, useMemo, useState } from "react";
import { DEFAULT_DESIGN } from "./design-presets";
import { api, ApiError } from "./api";
import AccountAccess from "./AccountAccess";
import RecipeLibrary from "./RecipeLibrary";
import CookingOptions from "./CookingOptions";
import NutritionPanel from "./NutritionPanel";
import RecipeDifficulty from "./RecipeDifficulty";
import OperationsReport from "./OperationsReport";
import RecipePresented from "./RecipePresented";
import { DEFAULT_LIBRARY_TIMEZONE, libraryTimezone, libraryReturn, libraryUrl, readLibraryFilters } from "./library-filters";
import { PRODUCT_INPUT_HINT } from "./product-input";
import HelpPage from "./HelpPage";
import RequestRestrictions from "./RequestRestrictions";
import ProfilePage, { EMPTY_PROFILE, ProfileData, ProviderName, ProviderOption } from "./ProfilePage";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { HistoryItem, Recipe, RecipeRequest, requestFromRecipe, updateHistory, retainPresentation, requestAfterGeneration } from "./recipe-library";
import { DIFFICULTY, readRecipeContext, refinementInstruction, combineRecipeWishes } from "./recipe-context";

type Mode = Recipe["mode"];
type Refinement = "clarify" | "adjust" | "replace";
type ColorTheme = "day" | "night";

function toApiDifficulty(value: number): number {
  return 6 - value;
}

function splitPreferences(value: string): string[] {
  return value.split(/[\n,;]/).map((item) => item.trim()).filter(Boolean);
}

export default function Workspace({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const returnToLibrary = libraryReturn(searchParams.get("return_to"));
  const inLibrary = pathname === "/favorites" || pathname === "/history";
  const [navigationTimezone, setNavigationTimezone] = useState(DEFAULT_LIBRARY_TIMEZONE);
  const libraryFilters = readLibraryFilters(searchParams, navigationTimezone);
  const favoritesHref = inLibrary ? libraryUrl("/favorites", searchParams.get("q") || "", 1, libraryFilters) : "/favorites";
  const historyHref = inLibrary ? libraryUrl("/history", searchParams.get("q") || "", 1, libraryFilters) : "/history";
  const view = pathname === "/help" ? "help" : pathname === "/profile" ? "profile" : pathname === "/history" || pathname === "/favorites" ? "library" : pathname.startsWith("/recipes/") ? "recipe" : "form";
  const [authReady, setAuthReady] = useState(false);
  const [profileData, setProfileData] = useState<ProfileData>(EMPTY_PROFILE);
  const [providers, setProviders] = useState<ProviderOption[]>([{ id: "default", name: "По настройкам сервера", available: true }]);
  const [healthContextAvailable, setHealthContextAvailable] = useState(false);
  const [provider, setProvider] = useState<ProviderName>("default");
  const [aiReview, setAiReview] = useState(false);
  const [tasteScore, setTasteScore] = useState<number | null>(null);
  const [clarityScore, setClarityScore] = useState<number | null>(null);
  function setView(next: "form" | "recipe" | "library") {
    router.push(next === "form" ? "/" : next === "library" ? "/favorites" : recipe?.id ? `/recipes/${recipe.id}` : "/recipes/current");
  }
  function rememberResult(value: Recipe, source: RecipeRequest, returnTo: string | null = returnToLibrary) {
    setRecipe(value); setRecipeRequest(source);
    window.sessionStorage.setItem("smartbite-current", JSON.stringify({ recipe: value, source, owner: email || "anonymous" }));
    const destination = value.id ? `/recipes/${value.id}` : "/recipes/current";
    router.push(destination + (returnTo ? `?return_to=${encodeURIComponent(returnTo)}` : ""));
  }
  async function deleteFullAccount() {
    if (!window.confirm("Удалить аккаунт, профиль, историю, избранное и отзывы? Публичные ссылки перестанут работать. Восстановить данные будет нельзя.")) return;
    setLoading(true);
    try { await api<void>("/api/account", { method: "DELETE" }, token); clearAccount(); setNotice("Аккаунт и связанные данные удалены."); }
    finally { setLoading(false); }
  }
  async function saveFullProfile(value: ProfileData) {
    setLoading(true);
    try {
      const saved = await api<ProfileData>("/api/profile", { method: "PUT", body: JSON.stringify(value) }, token);
      setProfileData(saved); setProfilePreferences(saved.preferences.join(", ")); setProfileExclusions([...saved.exclusions, ...saved.allergies].join(", "));
      setAiReview(saved.ai_review_enabled); setProvider(saved.provider);
    } finally { setLoading(false); }
  }
  const [mode, setMode] = useState<Mode>("from_products");
  const [products, setProducts] = useState("");
  const [preferences, setPreferences] = useState("");
  const [profilePreferences, setProfilePreferences] = useState("");
  const [profileError, setProfileError] = useState("");
  const [profileExclusions, setProfileExclusions] = useState("");
  const [requestExclusions, setRequestExclusions] = useState("");
  const [profileSetup, setProfileSetup] = useState(false);
  const [description, setDescription] = useState("");
  const [context, setContext] = useState("");
  const [difficultyMin, setDifficultyMin] = useState(1);
  const [difficultyMax, setDifficultyMax] = useState(5);
  const [equipment, setEquipment] = useState<string[]>([]);
  const [recipe, setRecipe] = useState<Recipe | null>(null);
  const [recipeRequest, setRecipeRequest] = useState<RecipeRequest | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [accountRefresh, setAccountRefresh] = useState(0);
  const [recipeAction, setRecipeAction] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [token, setToken] = useState("");
  const [email, setEmail] = useState("");
  const [accountOpen, setAccountOpen] = useState(false);
  const [needsVerification, setNeedsVerification] = useState(false);
  const [review, setReview] = useState("");
  const [liked, setLiked] = useState<boolean | null>(null);
  const [suitable, setSuitable] = useState<boolean | null>(null);
  const [ratingSaved, setRatingSaved] = useState(false);
  const [refinement, setRefinement] = useState<Refinement>("adjust");
  const [instruction, setInstruction] = useState("");
  const [shareMessage, setShareMessage] = useState("");
  const [shareLink, setShareLink] = useState("");
  const [notice, setNotice] = useState("");
  const [canViewAnalytics, setCanViewAnalytics] = useState(false);
  const [analyticsOpen, setAnalyticsOpen] = useState(false);
  const [theme, setTheme] = useState<ColorTheme>("day");

  const activeDifficulty = useMemo(() => difficultyMin === 1 && difficultyMax === 5
    ? "Любая"
    : `${DIFFICULTY[difficultyMin - 1]} — ${DIFFICULTY[difficultyMax - 1]}`,
  [difficultyMin, difficultyMax]);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(""), 6000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    setNavigationTimezone(libraryTimezone());
    void api<ProviderOption[]>("/api/generation/options").then(setProviders).catch(() => {});
    void api<{ health_context_available: boolean }>("/api/generation/capabilities").then((value) => setHealthContextAvailable(value.health_context_available)).catch(() => {});
    const savedTheme = window.localStorage.getItem("smartbite-theme");
    if (savedTheme === "night") {
      setTheme("night");
      document.body.dataset.theme = "night";
    }
    const savedToken = window.sessionStorage.getItem("smartbite-token") ?? "";
    const savedEmail = window.sessionStorage.getItem("smartbite-email") ?? "";
    setToken(savedToken);
    setEmail(savedEmail);
    setAuthReady(true);
    try {
      const saved = window.sessionStorage.getItem("smartbite-current");
      if (saved) {
        const value = JSON.parse(saved);
        if (value.owner === (savedEmail || "anonymous") && value.recipe?.title && value.source?.mode) {
          setRecipe(value.recipe); setRecipeRequest(value.source);
          restoreForm(value.recipe, value.source);
        }
      }
    } catch { window.sessionStorage.removeItem("smartbite-current"); }
  }, []);

  function toggleTheme() {
    const nextTheme = theme === "day" ? "night" : "day";
    setTheme(nextTheme);
    window.localStorage.setItem("smartbite-theme", nextTheme);
    document.body.dataset.theme = nextTheme;
  }

  useEffect(() => {
    if (!token) return;
    let active = true;
    const controller = new AbortController();
    setHistoryLoading(true);
    setHistoryError("");
    Promise.all([
      api<ProfileData>("/api/profile", { signal: controller.signal }, token),
      api<{ items: HistoryItem[] }>("/api/recipes/page?page_size=6", { signal: controller.signal }, token),
    ])
      .then(([profile, items]) => {
        if (!active) return;
        setProfileData(profile);
        setAiReview(profile.ai_review_enabled); setProvider(profile.provider);
        setProfilePreferences(profile.preferences.join(", "));
        setProfileExclusions([...profile.exclusions, ...profile.allergies].join(", "));
        setHistory(items.items);
        if (!profile.exclusions.length && !window.localStorage.getItem(`smartbite-profile-setup:${email}`)) {
          setProfileSetup(true);
          setAccountOpen(true);
        }
      })
      .catch((caught: unknown) => {
        if (!active) return;
        if (caught instanceof ApiError && (caught.status === 401 || caught.code === "EMAIL_NOT_VERIFIED")) {
          clearAccount();
          setNeedsVerification(caught.code === "EMAIL_NOT_VERIFIED");
          setAccountOpen(true);
        } else {
          setHistoryError("Не удалось загрузить профиль и историю. Проверьте соединение и повторите загрузку.");
        }
      })
      .finally(() => { if (active) setHistoryLoading(false); });
    api<unknown>("/api/admin/operations?period=today", { signal: controller.signal }, token)
      .then(() => { if (active) setCanViewAnalytics(true); })
      .catch(() => { if (active) setCanViewAnalytics(false); });
    return () => { active = false; controller.abort(); };
  }, [token, accountRefresh]);

  async function refreshAnalytics() {
    if (!token) return;
    try { await api<unknown>("/api/admin/operations?period=today", {}, token); setCanViewAnalytics(true); }
    catch { setCanViewAnalytics(false); }
  }

  function requestPayload(): RecipeRequest {
    return {
      mode,
      products: [],
      products_text: products.trim() || null,
      description: (mode === "preferences" ? combineRecipeWishes(description, preferences, context) : description.trim()) || null,
      preferences: mode === "preferences" ? [] : splitPreferences(preferences),
      exclusions: splitPreferences(requestExclusions),
      difficulty: difficultyMin === difficultyMax ? toApiDifficulty(difficultyMin) : null,
      difficulty_min: difficultyMin, difficulty_max: difficultyMax,
      equipment,
      request_context: mode === "preferences" ? null : context.trim() || null,
      ai_review_enabled: aiReview, provider,
    };
  }

  async function generateRecipe(): Promise<void> {
    setError("");
    setNotice("");
    setLoading(true);
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 35_000);
    try {
      if (mode === "from_products" && !products.trim()) throw new Error("Добавьте хотя бы один продукт.");
      const payload = requestPayload();
      if ((payload.description?.length ?? 0) > 1000) throw new Error("Сократите пожелания до 1000 символов. Текст остался в форме.");
      const endpoint = token ? "/api/recipes/generate" : "/api/v1/recipes/generate";
      const result = await api<Recipe>(endpoint, {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify(payload),
      }, token || undefined);
      rememberResult(result, requestAfterGeneration(payload, result));
      window.scrollTo({ top: 0, behavior: "smooth" });
      setReview("");
      setLiked(null);
      setSuitable(null);
      setTasteScore(null); setClarityScore(null);
      setRatingSaved(false);
      setShareMessage("");
      setShareLink("");
      setInstruction("");
      if (token && result.id) setHistory((items) => updateHistory(items, result as HistoryItem));
    } catch (caught) {
      setError(caught instanceof Error && caught.name === "AbortError"
        ? "Генератор не ответил вовремя. Все поля запроса сохранены; попробуйте ещё раз."
        : caught instanceof Error ? caught.message : "Не удалось получить рецепт.");
    } finally {
      window.clearTimeout(timeout);
      setLoading(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await generateRecipe();
  }

  async function regenerateRecipe() {
    setRefinement("replace");
    document.getElementById("recipe-refinement")?.scrollIntoView({ behavior: "smooth", block: "center" });
    document.getElementById("refinement-comment")?.focus({ preventScroll: true });
  }

  async function completeAuthentication(result: { access_token: string; email: string }) {
    window.sessionStorage.setItem("smartbite-token", result.access_token);
    window.sessionStorage.setItem("smartbite-email", result.email);
    setNeedsVerification(false);
    setToken(result.access_token);
    setEmail(result.email);
    setAccountOpen(false);
    setNotice("Вы вошли в аккаунт.");
  }

  async function saveProfile() {
    if (!token) return;
    setError("");
    setProfileError("");
    setLoading(true);
    try {
      const saved = await api<ProfileData>("/api/profile", {
        method: "PUT",
        body: JSON.stringify({ preferences: splitPreferences(profilePreferences), exclusions: splitPreferences(profileExclusions) }),
      }, token);
      setProfileData(saved);
      setProfilePreferences(saved.preferences.join(", "));
      setProfileExclusions(saved.exclusions.join(", "));
      window.localStorage.setItem(`smartbite-profile-setup:${email}`, "done");
      setProfileSetup(false);
      setAccountOpen(false);
      setNotice("Профиль обновлён. Предпочтения и исключения будут учитываться при каждом подборе.");
    } catch (caught) {
      setProfileError(caught instanceof Error ? caught.message : "Не удалось сохранить профиль.");
    } finally {
      setLoading(false);
    }
  }

  function skipProfileSetup() {
    window.localStorage.setItem(`smartbite-profile-setup:${email}`, "done");
    setProfileSetup(false);
    setAccountOpen(false);
    setNotice("Профиль можно заполнить или изменить в любой момент.");
  }

  function clearAccount() {
    window.sessionStorage.removeItem("smartbite-token");
    window.sessionStorage.removeItem("smartbite-email");
    setToken("");
    setHistory([]);
    setHistoryLoading(false);
    setHistoryError("");
    setRecipe(null);
    setRecipeRequest(null);
    setView("form");
    setMode("from_products");
    setEquipment([]);
    setDifficultyMin(1);
    setDifficultyMax(5);
    setPreferences("");
    setProfilePreferences("");
    setProfileError("");
    setProfileData(EMPTY_PROFILE);
    setAiReview(false); setProvider("default"); setTasteScore(null); setClarityScore(null);
    window.sessionStorage.removeItem("smartbite-current");
    router.push("/");
    setProfileExclusions("");
    setRequestExclusions("");
    setProducts("");
    setDescription("");
    setContext("");
    setReview("");
    setLiked(null);
    setSuitable(null);
    setRatingSaved(false);
    setShareMessage("");
    setShareLink("");
    setInstruction("");
    setAnalyticsOpen(false);
    setCanViewAnalytics(false);
    setProfileSetup(false);
    setAccountOpen(false);
    setError("");
  }

  async function logout() {
    try { await api<void>("/api/auth/logout", { method: "POST" }, token); } catch { /* Локальная сессия всё равно удаляется. */ }
    clearAccount();
    setNotice("Вы вышли из аккаунта.");
  }

  async function saveRating() {
    if (!recipe?.id || !token) return;
    setError("");
    setRecipeAction(true);
    try {
      const updated = await api<HistoryItem>(`/api/recipes/${recipe.id}/rating`, {
        method: "PUT",
        body: JSON.stringify({ liked, suitable, review: review.trim() || null, taste_score: tasteScore, clarity_score: clarityScore }),
      }, token);
      setRecipe((previous) => retainPresentation(updated, previous));
      setHistory((items) => updateHistory(items, updated));
      setRatingSaved(true);
      setNotice("Оценка сохранена.");
    } catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось сохранить оценку."); }
    finally { setRecipeAction(false); }
  }

  async function refineRecipe() {
    const comment = refinementInstruction(refinement, instruction);
    if (!recipe || !recipeRequest || !comment) return;
    setError("");
    setLoading(true);
    try {
      const updated = recipe.id && token
        ? await api<Recipe>(`/api/recipes/${recipe.id}/refine`, {
          method: "POST",
          body: JSON.stringify({ scope: refinement, instruction: comment, difficulty: recipeRequest.difficulty, difficulty_min: recipeRequest.difficulty_min, difficulty_max: recipeRequest.difficulty_max, equipment: recipeRequest.equipment, request_context: recipeRequest.request_context, provider: recipeRequest.provider, ai_review_enabled: aiReview }),
        }, token)
        : await api<Recipe>(token ? "/api/recipes/refine-transient" : "/api/v1/recipes/refine", {
          method: "POST",
          body: JSON.stringify({
            scope: refinement, instruction: comment, source: { ...recipeRequest, ai_review_enabled: aiReview },
            recipe: {
              title: recipe.title, ingredients: recipe.ingredients, steps: recipe.steps,
              preparation_time_minutes: recipe.preparation_time_minutes,
              missing_products: recipe.missing_products,
              estimated_difficulty: recipe.estimated_difficulty ?? null,
            },
          }),
        });
      rememberResult(updated, recipeRequest);
      window.scrollTo({ top: 0, behavior: "smooth" });
      setInstruction("");
      setRatingSaved(false);
      setLiked(null);
      setSuitable(null);
      setTasteScore(null); setClarityScore(null);
      setReview("");
      setShareMessage("");
      setShareLink("");
      if (updated.id && token) setHistory((items) => updateHistory(items, updated as HistoryItem));
    } catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось обработать уточнение."); }
    finally { setLoading(false); }
  }

  async function saveDifficulty(value: number | null) {
    if (!recipe?.id || !token) return;
    setRecipeAction(true);
    try {
      const updated = await api<HistoryItem>(`/api/recipes/${recipe.id}/difficulty`, {
        method: "PUT", body: JSON.stringify({ personal_difficulty: value }),
      }, token);
      setRecipe((current) => current?.id === updated.id ? retainPresentation(updated, current) : current);
      setHistory((items) => updateHistory(items, updated));
      setNotice(value == null ? "Возвращена исходная оценка сложности." : "Ваша оценка сложности сохранена.");
    } finally { setRecipeAction(false); }
  }

  async function shareRecipe() {
    if (!recipe?.id || !token) return;
    setError("");
    setShareMessage("");
    setRecipeAction(true);
    try {
      const result = await api<{ share_url: string }>(`/api/recipes/${recipe.id}/share`, { method: "POST" }, token);
      const shareToken = new URL(result.share_url).pathname.split("/").pop();
      if (!shareToken) throw new Error("Сервис не вернул ссылку на рецепт.");
      const publicUrl = `${window.location.origin}/shared/${encodeURIComponent(shareToken)}`;
      setShareLink(publicUrl);
      try {
        await navigator.clipboard.writeText(publicUrl);
        setShareMessage("Ссылка скопирована. По ней можно открыть рецепт без входа.");
      } catch {
        setShareMessage("Ссылку можно скопировать вручную:");
      }
    } catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось создать ссылку."); }
    finally { setRecipeAction(false); }
  }

  async function saveRecipe() {
    if (!recipe || !recipeRequest || !token) return;
    setError("");
    setRecipeAction(true);
    try {
      const saved = recipe.id
        ? await api<HistoryItem>(`/api/recipes/${recipe.id}/save`, { method: "PUT" }, token)
        : await api<HistoryItem>("/api/recipes/import", { method: "POST", body: JSON.stringify({ source: recipeRequest, recipe: { title: recipe.title, ingredients: recipe.ingredients, steps: recipe.steps, preparation_time_minutes: recipe.preparation_time_minutes, missing_products: recipe.missing_products, estimated_difficulty: recipe.estimated_difficulty ?? null } }) }, token);
      rememberResult(saved, recipeRequest);
      setHistory((items) => updateHistory(items, saved));
      setNotice("Рецепт добавлен в книгу.");
    } catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось сохранить рецепт."); }
    finally { setRecipeAction(false); }
  }

  async function removeFromFavorites() {
    if (!recipe?.id || !recipeRequest || !token) return;
    setError(""); setRecipeAction(true);
    try {
      const updated = await api<HistoryItem>(`/api/recipes/${recipe.id}/save`, { method: "DELETE" }, token);
      rememberResult(updated, recipeRequest);
      setHistory((items) => updateHistory(items, updated));
      setNotice("Рецепт убран из избранного. В истории он останется.");
    } catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось изменить избранное."); }
    finally { setRecipeAction(false); }
  }

  async function deleteRecipe() {
    if (!recipe?.id || !token || !window.confirm("Удалить рецепт из истории и книги? Его публичная ссылка тоже перестанет работать.")) return;
    setRecipeAction(true);
    setError("");
    try {
      await api<void>(`/api/recipes/${recipe.id}`, { method: "DELETE" }, token);
      setHistory((items) => items.filter((item) => item.id !== recipe.id));
      setRecipe(null);
      window.sessionStorage.removeItem("smartbite-current");
      setView("library");
      setShareMessage("");
      setShareLink("");
      setNotice("Рецепт удалён из истории и книги.");
    } catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось удалить рецепт."); }
    finally { setRecipeAction(false); }
  }

  async function openHistory(item: HistoryItem, returnTo?: string) {
    setError("");
    setLoading(true);
    let current: HistoryItem;
    try {
      current = await api<HistoryItem>(`/api/recipes/${item.id}`, {}, token);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Не удалось открыть рецепт.");
      return;
    } finally { setLoading(false); }
    loadRecipe(current);
    rememberResult(current, requestFromRecipe(current), libraryReturn(returnTo ?? null));
  }

  function restoreForm(current: Recipe, source: RecipeRequest) {
    setProvider(source.provider ?? "default");
    setMode(source.mode); setPreferences(source.preferences.join(", "));
    setRequestExclusions(source.exclusions.join(", ")); setProducts(source.products.join(", "));
    setDescription(source.description ?? "");
    const savedContext = readRecipeContext(source.request_context, source.difficulty, { minimum: source.difficulty_min, maximum: source.difficulty_max });
    setDifficultyMin(savedContext.min); setDifficultyMax(savedContext.max);
    setEquipment(source.equipment); setContext(savedContext.text);
  }
  function loadRecipe(current: Recipe) {
    const source = requestFromRecipe(current);
    setRecipe((previous) => retainPresentation(current, previous)); setRecipeRequest(source); restoreForm(current, source);
    setLiked(current.liked ?? null); setSuitable(current.suitable ?? null); setReview(current.review ?? "");
    setTasteScore(current.taste_score ?? null); setClarityScore(current.clarity_score ?? null);
    setRatingSaved(false); setShareMessage(""); setShareLink(""); setInstruction("");
  }
  useEffect(() => {
    if (!authReady || !pathname.startsWith("/recipes/")) return;
    const id = pathname.split("/").pop();
    if (id === "current" || !token || !id) return;
    let active = true;
    setLoading(true); setError("");
    api<HistoryItem>(`/api/recipes/${encodeURIComponent(id)}`, {}, token)
      .then((current) => { if (active) loadRecipe(current); })
      .catch((caught) => { if (active) { setRecipe(null); setError(caught instanceof Error ? caught.message : "Не удалось открыть рецепт."); } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [pathname, token, authReady]);

    return (
    <main className="page-shell" data-theme={theme} data-design={DEFAULT_DESIGN}>
      <header className="topbar">
        <Link className="brand" href="/" aria-label="SmartBite — главная"><span className="brand-symbol">sb</span><span>smartbite</span></Link>
        <div className="top-actions">
          <nav className="main-nav" aria-label="Основные разделы"><Link href="/" aria-current={view === "form" ? "page" : undefined}>Подобрать</Link>{token && <><Link href={favoritesHref} aria-current={pathname === "/favorites" ? "page" : undefined}>Избранное</Link><Link href={historyHref} aria-current={pathname === "/history" ? "page" : undefined}>История</Link></>}<Link href="/help" aria-current={view === "help" ? "page" : undefined}>Как это работает</Link></nav>
          <button className="theme-toggle" type="button" onClick={toggleTheme} aria-label={theme === "day" ? "Включить ночную расцветку" : "Включить дневную расцветку"} title={theme === "day" ? "Ночная расцветка" : "Дневная расцветка"}>
            {theme === "day" ? <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.2 15.1A8.3 8.3 0 0 1 8.9 3.8 8.5 8.5 0 1 0 20.2 15.1Z" /></svg> : <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42" /></svg>}
          </button>
          {token && canViewAnalytics && <button className="text-button analytics-link" onClick={() => { setAnalyticsOpen(true); void refreshAnalytics(); }}>Аналитика</button>}
          {token ? <Link className="account-chip" href="/profile" aria-label="Мой профиль">Мой профиль</Link> : <button className="button button-outline" disabled={loading} onClick={() => { setError(""); setAccountOpen(true); }}>Войти</button>}
        </div>
      </header>

      {analyticsOpen && token && canViewAnalytics && <section className="analytics-panel" aria-label="Аналитика SmartBite">
        <div className="analytics-title"><div><p className="section-overline">СВОДКА</p><h2>Как пользуются SmartBite</h2></div><button className="text-button" onClick={() => setAnalyticsOpen(false)}>Закрыть</button></div>
        <OperationsReport token={token} />
      </section>}

      {view === "recipe" && error && <div className="error-box" role="alert">{error}</div>}
      {view === "help" ? <HelpPage /> : view === "profile" || view === "library" || (view === "recipe" && pathname !== "/recipes/current") && !token ? (
        !authReady || historyLoading ? <p role="status">Загружаем личные данные…</p> : !token ? <section className="library-empty"><h1>Войдите в аккаунт</h1><p>Профиль, история и избранное доступны после входа.</p><button className="button button-primary" onClick={() => setAccountOpen(true)}>Войти</button></section> : view === "profile" ? <ProfilePage profile={profileData} providers={providers} healthContextAvailable={healthContextAvailable} onSave={saveFullProfile} onDelete={deleteFullAccount} onLogout={logout} loading={loading || profileData.email !== email} /> : <RecipeLibrary token={token} kind={pathname === "/favorites" ? "saved" : "history"} onOpen={openHistory} onNew={() => setView("form")} />
      ) : <div className={`content-grid ${view === "recipe" ? "show-recipe" : "show-form"}`} id="top">
        <section className="form-panel">
          <div className="section-heading"><div><p className="section-overline">ВАШ ЗАПРОС</p><h2>С чего начнём?</h2></div></div>
          <div className="mode-switch" role="tablist" aria-label="Способ подбора рецепта">
            <button role="tab" aria-selected={mode === "from_products"} className={mode === "from_products" ? "mode-tab active" : "mode-tab"} onClick={() => setMode("from_products")} type="button"><span className="tab-icon">▤</span><span><strong>Из того, что есть</strong><small>Подберём рецепт из продуктов дома</small></span></button>
            <button role="tab" aria-selected={mode === "preferences"} className={mode === "preferences" ? "mode-tab active" : "mode-tab"} onClick={() => setMode("preferences")} type="button"><span className="tab-icon">✳</span><span><strong>По настроению</strong><small>Идея, даже если нужно докупить</small></span></button>
          </div>

          <form onSubmit={submit}>
            {mode === "from_products" ? <label className="field"><span>Из каких продуктов готовим?</span><textarea value={products} onChange={(event) => setProducts(event.target.value)} placeholder="Картофель, яйца, зелень…" rows={3} maxLength={4000} required /><small>{PRODUCT_INPUT_HINT}</small></label> : <>
              <label className="field"><span>Пожелания к рецепту</span><textarea value={combineRecipeWishes(description, preferences, context)} maxLength={1000} rows={4} onChange={(event) => { setDescription(event.target.value); setPreferences(""); setContext(""); }} placeholder="Например: сытный азиатский ужин на двоих, неострый, соус отдельно. Продукты могу докупить." /><small>Здесь можно описать блюдо, вкус, стиль кухни, число порций и другие пожелания.</small></label>
              <label className="field"><span>Что уже есть <em>необязательно</em></span><textarea value={products} onChange={(event) => setProducts(event.target.value)} placeholder="Можно оставить пустым" rows={2} maxLength={4000} /><small>{PRODUCT_INPUT_HINT}</small></label>
            </>}

            {token && <div className="profile-exclusion-note"><span>Постоянно не предлагать:</span> {profileExclusions || "ничего не указано"} <button type="button" className="text-button" onClick={() => router.push("/profile")}>Изменить профиль</button></div>}
            <RequestRestrictions value={requestExclusions} onChange={setRequestExclusions} />
            {token && profilePreferences && <p className="profile-exclusion-note"><span>Ваши обычные предпочтения:</span> {profilePreferences}</p>}
            {mode === "from_products" && <label className="field"><span>Вкусы и стиль <em>для этого рецепта</em></span><input value={preferences} onChange={(event) => setPreferences(event.target.value)} placeholder="Например: острое, без жарки" /></label>}

            <div className="field range-field"><div className="field-title"><span>Сложность</span><strong>{activeDifficulty}</strong></div><div className="range-slider" style={{ "--range-start": `${(difficultyMin - 1) * 25}%`, "--range-end": `${(difficultyMax - 1) * 25}%` } as CSSProperties}><span className="range-track"/><span className="range-selected"/><input aria-label="Минимальная сложность" type="range" min="1" max="5" step="1" value={difficultyMin} onChange={(event) => setDifficultyMin(Math.min(Number(event.target.value), difficultyMax))} /><input aria-label="Максимальная сложность" type="range" min="1" max="5" step="1" value={difficultyMax} onChange={(event) => setDifficultyMax(Math.max(Number(event.target.value), difficultyMin))} /></div><div className="range-ends"><span>Легко</span><span>Сложно</span></div></div>

            <CookingOptions key={token || "anonymous"} selected={equipment} onChange={setEquipment} />

            {mode === "from_products" && <label className="field context-field"><span>Что ещё учесть? <em>необязательно</em></span><textarea value={context} maxLength={900} onChange={(event) => setContext(event.target.value)} placeholder="Например: на двоих, хочу хрустящую корочку, соус подать отдельно. Можно описать пожелания своими словами." rows={4} /><small>{context.length}/900 · Только для этого рецепта.</small></label>}
            <div className="field"><label htmlFor="request-provider">Генератор</label><select id="request-provider" value={provider} onChange={(event) => setProvider(event.target.value as ProviderName)}>{providers.map((value) => <option key={value.id} value={value.id} disabled={!value.available}>{value.name}{value.available ? "" : " — не подключён"}</option>)}</select></div>
            <label className="profile-toggle request-review"><input type="checkbox" checked={aiReview} onChange={(event) => setAiReview(event.target.checked)} /><span><strong>Дополнительная ИИ-проверка</strong><small>Проверить рецепт отдельным запросом модели перед показом. Это займёт больше времени.</small></span></label>
            <div className="safety-note"><span aria-hidden="true">i</span><p>Проверка учитывает только названия из ограниченного словаря. Она не выявляет скрытые компоненты и следы перекрёстного загрязнения и не является медицинской гарантией.</p></div>
            {error && <div className="error-box" role="alert">{error}<small>Ваш запрос остался в форме.</small></div>}
            <button className="button button-primary submit-button" type="submit" disabled={loading}>{loading ? <><span className="spinner" /> Готовим идею…</> : <>Подобрать рецепт <span aria-hidden="true">↗</span></>}</button>
            <p className="account-hint">{token ? profileData.save_history ? `История сохранится в аккаунте ${email}` : "История отключена: результат можно сохранить вручную." : <>Можно попробовать без входа. <button type="button" onClick={() => setAccountOpen(true)}>Войдите</button>, чтобы сохранять историю и отзывы.</>}</p>
          </form>
        </section>

        <section className="result-panel" aria-live="polite">
          {recipe && (pathname === "/recipes/current" || !pathname.startsWith("/recipes/") || recipe.id === Number(pathname.split("/").pop())) ? <article className="recipe-result" id="recipe-result">
            <RecipePresented receipt={recipe.presentation_receipt} token={token || undefined} elementId="recipe-result" />
            {returnToLibrary && <button className="text-button" type="button" onClick={() => router.push(returnToLibrary)}>← К списку с фильтрами</button>}
            <div className="recipe-navigation"><button className="text-button" type="button" disabled={loading || recipeAction} onClick={() => { setView("form"); window.scrollTo({ top: 0, behavior: "smooth" }); }}>← Изменить запрос</button><button className="button button-outline" type="button" onClick={regenerateRecipe} disabled={loading || recipeAction}>{loading ? "Готовим…" : "Другой рецепт по тем же вводным"}</button></div>
            {error && <div className="error-box" role="alert">{error}<small>Текущий рецепт остался на экране.</small></div>}
            <div className="result-topline"><span className="result-label"><i /> {recipe.generator === "ai" ? "РЕЦЕПТ ГОТОВ" : "ДЕМО-РЕЖИМ"}</span>{recipe.preparation_time_minutes && <span className="time-badge">◷ {recipe.preparation_time_minutes} мин</span>}</div>
            <h2>{recipe.title}</h2>
            {!!recipe.input_products?.length && <p className="recipe-input-summary"><strong>Распознаны продукты:</strong> {recipe.input_products.join(", ")}</p>}
            <div className="recipe-tags">{recipe.mode === "preferences" && <span>По пожеланиям</span>}</div>
            <RecipeDifficulty recipe={recipe} token={token} busy={loading || recipeAction} onSave={saveDifficulty} />
            {recipe.missing_products.length > 0 && <div className="missing-box"><strong>Можно докупить</strong><span>{recipe.missing_products.join(" · ")}</span></div>}
            <div className="result-columns"><div className="recipe-section"><h3><span>01</span> Ингредиенты</h3><ul>{recipe.ingredients.map((item, index) => <li key={`${item.name}-${index}`}><span>{item.name}</span>{item.quantity && <small>{item.quantity}</small>}</li>)}</ul></div>
              <div className="recipe-section steps-section"><h3><span>02</span> Приготовление</h3><ol>{recipe.steps.map((step, index) => <li key={`${index}-${step.instruction}`}><i>{String(index + 1).padStart(2, "0")}</i><div>{step.instruction}{step.duration_minutes && <small>{step.duration_minutes} мин</small>}</div></li>)}</ol></div></div>
            {recipe.equipment && recipe.equipment.length > 0 && <p className="recipe-footnote">Выбранные варианты приготовления: {recipe.equipment.join(", ")}</p>}
            <p className="recipe-footnote">{recipe.review_status === "passed" ? "Проверки структуры, состава и дополнительная ИИ-проверка выполнены." : "Проверки структуры и состава выполнены. Дополнительная ИИ-проверка не запрашивалась."}</p>
            <p className="recipe-warning">{recipe.warning}</p>
            {token && <div className="recipe-actions"><button className="button button-secondary" type="button" onClick={saveRecipe} disabled={recipe.is_saved || recipeAction || loading}>{recipe.is_saved ? "В книге рецептов ✓" : "Сохранить в книгу"}</button>{recipe.id && <>{recipe.is_saved && <button className="text-button" type="button" onClick={removeFromFavorites} disabled={recipeAction || loading}>Убрать из избранного</button>}<button className="text-button" type="button" onClick={shareRecipe} disabled={recipeAction || loading}>↗ Поделиться</button><button className="text-button recipe-delete" type="button" onClick={deleteRecipe} disabled={recipeAction || loading}>Удалить рецепт</button></>}</div>}

            <NutritionPanel recipe={recipe} token={token} />
            <div className="feedback-box"><div className="feedback-heading"><div><p className="section-overline">ВАШЕ МНЕНИЕ</p><h3>Как вам результат?</h3></div><span>помогает улучшать подбор</span></div>
              <div className="rating-row"><div><span>Понравился</span><div className="choice-buttons"><button className={liked === true ? "choice active" : "choice"} onClick={() => { setLiked(true); setRatingSaved(false); }} type="button">Да</button><button className={liked === false ? "choice active" : "choice"} onClick={() => { setLiked(false); setRatingSaved(false); }} type="button">Нет</button></div></div>
                <div><span>Подходит мне</span><div className="choice-buttons"><button className={suitable === true ? "choice active" : "choice"} onClick={() => { setSuitable(true); setRatingSaved(false); }} type="button">Да</button><button className={suitable === false ? "choice active" : "choice"} onClick={() => { setSuitable(false); setRatingSaved(false); }} type="button">Нет</button></div></div></div>
              <div className="score-fields">{([['taste', 'Оценка вкуса', tasteScore, setTasteScore], ['clarity', 'Понятность шагов', clarityScore, setClarityScore]] as const).map(([key, title, value, change]) => <div className="field" key={key}><label htmlFor={`score-${key}`}>{title}</label><select id={`score-${key}`} value={value ?? ""} onChange={(event) => { change(event.target.value ? Number(event.target.value) : null); setRatingSaved(false); }}><option value="">Не оценивать</option>{[1,2,3,4,5].map((score) => <option key={score} value={score}>{score} из 5</option>)}</select></div>)}</div>
              <label className="field review-field"><span>Комментарий <em>необязательно</em></span><textarea rows={2} value={review} onChange={(event) => { setReview(event.target.value); setRatingSaved(false); }} placeholder="Что понравилось или что изменить?" /></label>
              {token && recipe.id ? <button className="button button-secondary" type="button" onClick={saveRating} disabled={loading || recipeAction || (liked === null && suitable === null && !review.trim() && tasteScore === null && clarityScore === null)}>{ratingSaved ? "Оценка сохранена ✓" : "Сохранить отзыв"}</button> : <p className="login-prompt">Войдите, чтобы сохранить оценку и отзыв.</p>}
            </div>

            <div className="refine-box" id="recipe-refinement"><div className="feedback-heading"><div><p className="section-overline">ДОРАБОТАТЬ РЕЦЕПТ</p><h3>Что изменить или уточнить?</h3></div></div>
              <div className="refine-options"><button className={refinement === "clarify" ? "refine-option active" : "refine-option"} onClick={() => setRefinement("clarify")} type="button">Задать вопрос</button><button className={refinement === "adjust" ? "refine-option active" : "refine-option"} onClick={() => setRefinement("adjust")} type="button">Немного изменить</button><button className={refinement === "replace" ? "refine-option active" : "refine-option"} onClick={() => setRefinement("replace")} type="button">Заменить рецепт</button></div>
              <label className="field refinement-comment"><span>{refinement === "replace" ? "Что учесть в новом рецепте?" : "Комментарий к рецепту"}<em>{refinement === "replace" ? "необязательно" : "своими словами"}</em></span><div className="refine-input"><textarea id="refinement-comment" value={instruction} maxLength={1000} onChange={(event) => setInstruction(event.target.value)} placeholder={refinement === "clarify" ? "Что объяснить подробнее?" : refinement === "replace" ? "Например: хочу суп вместо запеканки. Или оставьте поле пустым — предложим другой вариант." : "Например: замени рис на булгур; сделай соус менее острым"} rows={4} /><button className="button button-dark" onClick={refineRecipe} disabled={loading || recipeAction || !refinementInstruction(refinement, instruction)} type="button">{loading ? "Отправляем…" : refinement === "replace" ? "Предложить другой рецепт →" : "Отправить пожелание →"}</button></div></label>
            </div>
            {token && recipe.id && shareMessage && <div className="share-row"><small>{shareMessage}</small>{shareLink && <a className="share-link" href={shareLink}>{shareLink}</a>}</div>}
          </article> : <div className="result-empty"><div className="empty-art"><span className="empty-ring ring-a"/><span className="empty-ring ring-b"/><span className="empty-center">✳</span><span className="empty-spark spark-a">✦</span><span className="empty-spark spark-b">·</span></div><p className="section-overline">РЕЦЕПТ ПОЯВИТСЯ ЗДЕСЬ</p><h2>{error ? "Не удалось получить рецепт" : "Что приготовим?"}</h2><p>{error ? "Проверьте запрос и попробуйте ещё раз." : "Выберите продукты или опишите блюдо, которое хочется приготовить."}</p><div className="empty-rule"/><span className="empty-caption">МОЖНО НАЧАТЬ БЕЗ ВХОДА</span></div>}
        </section>
      </div>}

      {token && view === "form" && <section className="history-section"><div className="history-heading"><div><p className="section-overline">ВАШИ ИДЕИ</p><h2>Недавние рецепты</h2></div><button className="text-button" type="button" onClick={() => router.push("/history")}>Вся история →</button></div>{historyError && <div className="error-box" role="alert">{historyError}<button type="button" className="text-button" onClick={() => setAccountRefresh((value) => value + 1)}>Повторить загрузку</button></div>}{historyLoading ? <p role="status">Загружаем историю…</p> : history.length ? <div className="history-list">{history.slice(0, 6).map((item) => <button className="history-item" disabled={loading} type="button" key={item.id} onClick={() => openHistory(item)}><span className="history-bullet">✳</span><span><strong>{item.title}</strong><small>{item.mode === "from_products" ? "Из продуктов дома" : "По пожеланиям"}</small></span><span className="history-arrow">↗</span></button>)}</div> : !historyError && <p className="history-empty">Сгенерируйте первый рецепт — он появится здесь.</p>}</section>}

      <footer className="footer"><Link className="brand footer-brand" href="/"><span className="brand-symbol">sb</span><span>smartbite</span></Link><span>Идеи для кухни, которая у вас есть.</span><span>Рецепты требуют проверки перед приготовлением.</span></footer>

      {notice && <div className="toast" role="status">{notice}<button onClick={() => setNotice("")} aria-label="Закрыть уведомление">×</button></div>}
      {error && accountOpen && <div className="toast toast-error" role="alert">{error}<button onClick={() => setError("")} aria-label="Закрыть уведомление">×</button></div>}
      {children}
      {accountOpen && <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setAccountOpen(false); }}>
        <section className="account-modal" role="dialog" aria-modal="true" aria-labelledby="account-title">
          <button className="modal-close" onClick={() => setAccountOpen(false)} aria-label="Закрыть">×</button>
          {token ? <>
            <p className="section-overline">ПРОФИЛЬ ПИТАНИЯ</p>
            <h2 id="account-title">{profileSetup ? "Что учитывать в ваших рецептах?" : "Ваши предпочтения"}</h2>
            <p className="modal-email">{email}</p>
            <p className="modal-copy">Эти данные сохраняются в аккаунте и учитываются при каждом подборе. Их можно изменить в любой момент.</p>
            <label className="field"><span>Продукты, которые не предлагать <em>необязательно</em></span>
              <textarea rows={3} value={profileExclusions} onChange={(event) => setProfileExclusions(event.target.value)} placeholder="Например: молоко, арахис" />
              <small>Через запятую или с новой строки. Это постоянные исключения; разовые указываются в запросе.</small>
            </label>
            <label className="field"><span>Предпочтения в еде <em>необязательно</em></span>
              <textarea rows={3} value={profilePreferences} onChange={(event) => setProfilePreferences(event.target.value)} placeholder="Например: итальянская кухня, неострое, больше овощей" />
              <small>Короткие фразы через запятую или с новой строки: любимые блюда, кухни и вкусы.</small>
            </label>
            {profileError && <p className="error-box" role="alert">{profileError}</p>}
            <button className="button button-primary modal-submit" onClick={saveProfile} disabled={loading}>{loading ? "Сохраняем…" : "Сохранить профиль"}</button>
            {profileSetup && <button className="text-button modal-skip" type="button" onClick={skipProfileSetup}>Пропустить, заполню позже</button>}
            <button className="button button-dark modal-submit" onClick={logout} disabled={loading || recipeAction}>Выйти</button>
          </> : <AccountAccess email={email} onEmailChange={setEmail} onAuthenticated={completeAuthentication} initialVerification={needsVerification} />}
        </section>
      </div>}
    </main>
  );
}
