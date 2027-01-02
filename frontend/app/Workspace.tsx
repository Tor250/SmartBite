"use client";

import SkipLink from "./SkipLink";

import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { DEFAULT_DESIGN } from "./design-presets";
import { api, ApiError, generationErrorMessage, watchSessionRejections, type SessionRejection } from "./api";
import AccountAccess from "./AccountAccess";
import AccountDialog from "./AccountDialog";
import FeedbackDialog, { type FeedbackContext } from "./FeedbackDialog";
import FeedbackReports from "./FeedbackReports";
import RecipeLibrary from "./RecipeLibrary";
import BookSuggestions from "./BookSuggestions";
import CookingOptions from "./CookingOptions";
import RecipeFeedback from "./RecipeFeedback";
import RecipeDifficulty from "./RecipeDifficulty";
import DifficultyRange from "./DifficultyRange";
import OperationsReport from "./OperationsReport";
import RecipePresented from "./RecipePresented";
import { DEFAULT_LIBRARY_TIMEZONE, libraryTimezone, libraryReturn, libraryUrl, readLibraryFilters } from "./library-filters";
import { PRODUCT_INPUT_HINT } from "./product-input";
import HelpPage from "./HelpPage";
import RequestRestrictions from "./RequestRestrictions";
import ProfilePage, { EMPTY_PROFILE, ProfileData, ProviderName, ProviderOption, type ProfileEditorDraft } from "./ProfilePage";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { HistoryItem, Recipe, RecipeRequest, effectiveDifficulty, requestFromRecipe, updateHistory, retainPresentation, requestAfterGeneration, recipeOwner, prepareRecipeImport, pendingRecipeImport, recipeImportBody } from "./recipe-library";
import { DIFFICULTY, readRecipeContext, refinementInstruction, combineRecipeWishes, personalRecipeIdeaWishes } from "./recipe-context";
import { copyRecovery, recoveryRoute, checkedRecoveryRecipe, EMPTY_RECOVERY_NOTES, type RecoveryContext } from "./session-recovery";

type Mode = Recipe["mode"];
type Refinement = "clarify" | "adjust";
type ColorTheme = "day" | "night";
type RequestPanel = "restrictions" | "options" | "products";
const REQUEST_WISHES_LIMIT = 1000;
const REQUEST_WISH_PRESETS = ["Без жарки", "На двоих", "Пряное"];
const EXCLUSION_NOTICE = "Проверка учитывает только названия из ограниченного словаря. Она не выявляет скрытые компоненты и следы перекрёстного загрязнения и не является медицинской гарантией.";

function toApiDifficulty(value: number): number {
  return 6 - value;
}

function splitPreferences(value: string): string[] {
  return value.split(/[\n,;]/).map((item) => item.trim()).filter(Boolean);
}


type RecipeSaveScope = {
  token: string; owner: string; route: string; recipe: Recipe | null; source: RecipeRequest | null;
};
function sameRecipeSaveScope(left: RecipeSaveScope | null, right: RecipeSaveScope): boolean {
  return !!left && left.token === right.token && left.owner === right.owner && left.route === right.route
    && left.recipe === right.recipe && left.source === right.source;
}
function storedRecipeSaveOwner(scope: RecipeSaveScope): boolean {
  try {
    return window.sessionStorage.getItem("smartbite-token") === scope.token
      && recipeOwner(window.sessionStorage.getItem("smartbite-email") || "") === scope.owner;
  } catch { return false; }
}

type RecipeFlightScope = Pick<RecipeSaveScope, "token" | "owner" | "route">;
type RecipeFlight = {
  kind: "generation" | "open";
  scope: RecipeFlightScope; controller: AbortController;
  feedback: { owner: string; context: FeedbackContext } | null;
};
function sameRecipeFlightScope(left: RecipeFlightScope, right: RecipeFlightScope): boolean {
  return left.token === right.token && left.owner === right.owner && left.route === right.route;
}
function storedRecipeFlightOwner(scope: RecipeFlightScope): boolean {
  try {
    return (window.sessionStorage.getItem("smartbite-token") || "") === scope.token
      && recipeOwner(window.sessionStorage.getItem("smartbite-email") || "") === scope.owner;
  } catch { return false; }
}

const RECIPE_SECTIONS = [
  ["cooking", "Приготовление"],
  ["review", "Отзыв"],
  ["refine", "Доработка"],
] as const;
type RecipeSection = (typeof RECIPE_SECTIONS)[number][0];

const WORKSPACE_ICONS = {
  cook: "M5 3v6a3 3 0 0 0 6 0V3M8 3v18m11 0V3c-3 2-4 5-4 9h4",
  book: "M6 4h12v17l-6-4-6 4z",
  history: "M3 11a9 9 0 1 1 2 7m-2-7V5m0 6h6m3-4v5l3 2",
  profile: "M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2",
  login: "M14 4h6v16h-6m-2-12 4 4-4 4m4-4H3",
  feedback: "M20 5H4v12h4v4l5-4h7zM8 9h8m-8 4h6",
  analytics: "M4 20h16M7 16v-4m5 4V8m5 8V4",
  menu: "M4 6h16M4 12h16M4 18h16",
  expand: "m9 6 6 6-6 6",
  collapse: "m15 6-6 6 6 6",
  moon: "M20.2 15.1A8.3 8.3 0 0 1 8.9 3.8 8.5 8.5 0 1 0 20.2 15.1Z",
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM12 2v2m0 16v2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42",
};

function WorkspaceIcon({ name }: { name: keyof typeof WORKSPACE_ICONS }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d={WORKSPACE_ICONS[name]} /></svg>;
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
  const view = pathname === "/help" ? "help" : pathname === "/profile" ? "profile" : pathname === "/feedback" ? "feedback" : pathname === "/recommendations" ? "recommendations" : pathname === "/history" || pathname === "/favorites" ? "library" : pathname.startsWith("/recipes/") ? "recipe" : "form";
  const [authReady, setAuthReady] = useState(false);
  const [profileData, setProfileData] = useState<ProfileData>(EMPTY_PROFILE);
  const [providers, setProviders] = useState<ProviderOption[]>([{ id: "default", name: "По настройкам сервера", available: true }]);
  const [healthContextAvailable, setHealthContextAvailable] = useState(false);
  const [provider, setProvider] = useState<ProviderName>("default");
  const [aiReview, setAiReview] = useState(false);
  const [tasteScore, setTasteScore] = useState<number | null>(null);
  const [clarityScore, setClarityScore] = useState<number | null>(null);
  const [sidebarExpanded, setSidebarExpanded] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const mobileMenuButton = useRef<HTMLButtonElement>(null);
  const [editReturnHref, setEditReturnHref] = useState<string | null>(null);
  const editingRequest = view === "form" && searchParams.get("edit") === "request" && !!editReturnHref;
  function setView(next: "form" | "library") {
    invalidateRecipeSave();
    cancelRecipeOpen();
    setEditReturnHref(null);
    router.push(next === "form" ? "/" : "/favorites");
  }
  function rememberResult(value: Recipe, source: RecipeRequest, returnTo: string | null = returnToLibrary) {
    invalidateRecipeSave();
    setEditReturnHref(null);
    setRecipe(value); setRecipeRequest(source);
    window.sessionStorage.setItem("smartbite-current", JSON.stringify({ recipe: value, source, owner: email || "anonymous" }));
    const destination = value.id ? `/recipes/${value.id}` : "/recipes/current";
    router.push(destination + (returnTo ? `?return_to=${encodeURIComponent(returnTo)}` : ""));
  }
  async function deleteFullAccount() {
    if (!window.confirm("Удалить аккаунт, профиль, историю, избранное и отзывы? Публичные ссылки перестанут работать. Восстановить данные будет нельзя.")) return;
    const owner = recipeOwner(email), expectedToken = token;
    if (!currentActor(expectedToken, owner)) return;
    setLoading(true);
    try { await api<void>("/api/account", { method: "DELETE" }, token); if (currentActor(expectedToken, owner)) { clearAccount(); setNotice("Аккаунт и связанные данные удалены."); } }
    finally { if (currentActor(expectedToken, owner)) setLoading(false); }
  }
  async function saveFullProfile(value: ProfileData) {
    const owner = recipeOwner(email), expectedToken = token;
    if (!currentActor(expectedToken, owner)) return;
    setLoading(true);
    try {
      const saved = await api<ProfileData>("/api/profile", { method: "PUT", body: JSON.stringify(value) }, token);
      if (!currentActor(expectedToken, owner)) return;
      setProfileData(saved); setProfilePreferences(saved.preferences.join(", ")); setProfileExclusions([...saved.exclusions, ...saved.allergies].join(", "));
      profileDraft.current = null; setRecoveredProfileDraft(null);
      setAiReview(saved.ai_review_enabled); setProvider(saved.provider);
    } finally { if (currentActor(expectedToken, owner)) setLoading(false); }
  }
  const [mode, setMode] = useState<Mode>("from_products");
  const [products, setProducts] = useState("");
  const [preferences, setPreferences] = useState("");
  const [profilePreferences, setProfilePreferences] = useState("");
  const [profileError, setProfileError] = useState("");
  const [profileExclusions, setProfileExclusions] = useState("");
  const [requestExclusions, setRequestExclusions] = useState("");
  const [requestPanel, setRequestPanel] = useState<RequestPanel | null>(null);
  const [profileSetup, setProfileSetup] = useState(false);
  const [description, setDescription] = useState("");
  const [context, setContext] = useState("");
  const [difficultyMin, setDifficultyMin] = useState(1);
  const [difficultyMax, setDifficultyMax] = useState(5);
  const [equipment, setEquipment] = useState<string[]>([]);
  const [recipe, setRecipe] = useState<Recipe | null>(null);
  const [recipeRequest, setRecipeRequest] = useState<RecipeRequest | null>(null);
  const [recipeSection, setRecipeSection] = useState<RecipeSection>("cooking");
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [accountRefresh, setAccountRefresh] = useState(0);
  const [recipeAction, setRecipeAction] = useState(false);
  const [{ message: error, reportable: reportableError }, setErrorState] = useState({ message: "", reportable: true });
  function setError(message: string, reportable = true) {
    setErrorState((previous) => previous.message === message && previous.reportable === reportable
      ? previous : { message, reportable });
  }
  function showGenerationError(caught: unknown, fallback: string) {
    const rejection = caught instanceof ApiError && caught.status >= 400 && caught.status < 500 && caught.status !== 429;
    setError(generationErrorMessage(caught, fallback), !rejection);
  }
  const [recipeOpenError, setRecipeOpenError] = useState<{ scope: RecipeFlightScope; message: string } | null>(null);
  const [feedbackOpen, setFeedbackOpen] = useState<"feedback" | "problem" | null>(null);
  const lastGeneration = useRef<{ owner: string; context: FeedbackContext } | null>(null);
  const [loading, setLoading] = useState(false);
  const [token, setToken] = useState("");
  const showRecent = !!token && (history.length > 0 || historyLoading || !!historyError);
  useEffect(() => { setFeedbackOpen(null); resetRecipeSections(); }, [token]);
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
  const recoveryContext = useRef<RecoveryContext | null>(null);
  const profileDraft = useRef<{ owner: string; value: ProfileEditorDraft } | null>(null);
  const [recoveredProfileDraft, setRecoveredProfileDraft] = useState<ProfileEditorDraft | null>(null);
  const restoredRecipeRead = useRef<{ token: string; id: number } | null>(null);
  const [sessionRecovery, setSessionRecovery] = useState<{ owner: string; reason: SessionRejection["reason"] | "pending" } | null>(null);
  const [restoringSession, setRestoringSession] = useState(false);
  const recoveryFlight = useRef<{ controller: AbortController; token: string; signature: string } | null>(null);
  const currentRecoverySignature = JSON.stringify({ token, email, route: pathname + "?" + searchParams.toString(),
    mode, products, description, preferences, requestExclusions, difficultyMin, difficultyMax, equipment, context,
    provider, aiReview, recipe, recipeRequest, review, liked, suitable, tasteScore, clarityScore, instruction, refinement, recipeSection });
  const recoverySignature = useRef(currentRecoverySignature);
  recoverySignature.current = currentRecoverySignature;
  const recoveryHandler = useRef<(event: SessionRejection) => void>(() => {});
  recoveryHandler.current = event => startSessionRecovery(event.token, event.reason);
  useEffect(() => {
    const stop = watchSessionRejections(event => recoveryHandler.current(event));
    return () => { stop(); recoveryFlight.current?.controller.abort(); recoveryFlight.current = null; recoveryContext.current = null; };
  }, []);
  useEffect(() => {
    const flight = recoveryFlight.current;
    if (flight && flight.signature !== currentRecoverySignature) {
      flight.controller.abort(); recoveryFlight.current = null; setRestoringSession(false);
      setNotice("Экран изменился. Восстановление отменено; его можно повторить вручную.");
    }
  }, [currentRecoverySignature]);
  const editionFocus = useRef<"request" | "recipe" | null>(null);

  const saveAlive = useRef(false);
  const saveRevision = useRef(0);
  const saveRequest = useRef<{ controller: AbortController; revision: number } | null>(null);
  const saveScope = useRef<RecipeSaveScope | null>(null);
  const [deletedImport, setDeletedImport] = useState<{ scope: RecipeSaveScope; key: string } | null>(null);
  const currentSaveScope: RecipeSaveScope = {
    token, owner: recipeOwner(email), route: pathname + "?" + searchParams.toString(), recipe, source: recipeRequest,
  };
  if (!sameRecipeSaveScope(saveScope.current, currentSaveScope)) {
    saveScope.current = currentSaveScope;
    saveRevision.current += 1;
  }
  const renderedSaveRevision = saveRevision.current;
  const visibleDeletedImport = deletedImport && sameRecipeSaveScope(deletedImport.scope, currentSaveScope)
    ? deletedImport : null;

  function invalidateRecipeSave() {
    saveRevision.current += 1;
    if (saveRequest.current) {
      saveRequest.current.controller.abort();
      saveRequest.current = null;
      setRecipeAction(false);
    }
    setDeletedImport(null);
  }
  useEffect(() => {
    saveAlive.current = true;
    return () => {
      saveAlive.current = false;
      saveRevision.current += 1;
      saveRequest.current?.controller.abort();
      saveRequest.current = null;
    };
  }, []);
  useEffect(() => {
    if (saveRequest.current && saveRequest.current.revision !== saveRevision.current) {
      saveRequest.current.controller.abort();
      saveRequest.current = null;
      setRecipeAction(false);
    }
  }, [token, email, currentSaveScope.route, recipe, recipeRequest]);


  const recipeFlight = useRef<RecipeFlight | null>(null);
  const recipeFlightAlive = useRef(false);
  const currentRecipeFlightScope: RecipeFlightScope = {
    token, owner: recipeOwner(email), route: pathname + "?" + searchParams.toString(),
  };
  const visibleRecipeOpenError = recipeOpenError && sameRecipeFlightScope(recipeOpenError.scope, currentRecipeFlightScope)
    ? recipeOpenError.message : null;
  const recipeFlightScope = useRef(currentRecipeFlightScope);
  recipeFlightScope.current = currentRecipeFlightScope;

  function currentActor(expectedToken: string, owner: string) {
    return !!expectedToken && saveAlive.current && recipeFlightScope.current.token === expectedToken
      && recipeFlightScope.current.owner === owner && storedRecipeFlightOwner({ token: expectedToken, owner, route: "" });
  }

  function beginRecipeAction() {
    const scope = currentSaveScope;
    if (!recipe || !token || loading || recipeAction || saveRequest.current || !saveAlive.current
      || !sameRecipeSaveScope(saveScope.current, scope) || !storedRecipeSaveOwner(scope)) return null;
    const attempt = { controller: new AbortController(), revision: saveRevision.current };
    saveRequest.current = attempt; setRecipeAction(true);
    return { signal: attempt.controller.signal,
      current: () => saveAlive.current && saveRequest.current === attempt && !attempt.controller.signal.aborted
        && saveRevision.current === attempt.revision && sameRecipeSaveScope(saveScope.current, scope)
        && storedRecipeSaveOwner(scope),
      finish: () => { if (saveRequest.current === attempt) { saveRequest.current = null; if (saveAlive.current) setRecipeAction(false); } } };
  }

  function recipeFlightCurrent(flight: RecipeFlight): boolean {
    return recipeFlightAlive.current && recipeFlight.current === flight && !flight.controller.signal.aborted
      && sameRecipeFlightScope(recipeFlightScope.current, flight.scope) && storedRecipeFlightOwner(flight.scope);
  }
  function clearFlightFeedback(flight: RecipeFlight) {
    if (flight.feedback && lastGeneration.current === flight.feedback) lastGeneration.current = null;
  }
  function cancelRecipeFlight() {
    const flight = recipeFlight.current;
    if (!flight) return;
    recipeFlight.current = null;
    clearFlightFeedback(flight);
    flight.controller.abort();
    if (recipeFlightAlive.current) setLoading(false);
  }
  function cancelRecipeOpen() {
    if (recipeFlight.current?.kind === "open") cancelRecipeFlight();
  }
  function beginRecipeFlight(kind: RecipeFlight["kind"] = "generation"): RecipeFlight | null {
    if (!authReady || !recipeFlightAlive.current || recipeFlight.current || loading || recipeAction
      || !sameRecipeFlightScope(recipeFlightScope.current, currentRecipeFlightScope)) return null;
    if (!storedRecipeFlightOwner(currentRecipeFlightScope)) {
      setError("Сессия изменилась или недоступна. Обновите страницу перед новым запросом.");
      return null;
    }
    const flight = { kind, scope: currentRecipeFlightScope, controller: new AbortController(), feedback: null };
    recipeFlight.current = flight;
    return flight;
  }
  function finishRecipeFlight(flight: RecipeFlight) {
    if (recipeFlight.current !== flight) return;
    if (!recipeFlightCurrent(flight)) clearFlightFeedback(flight);
    recipeFlight.current = null;
    if (recipeFlightAlive.current) setLoading(false);
  }
  useEffect(() => {
    recipeFlightAlive.current = true;
    return () => { recipeFlightAlive.current = false; cancelRecipeFlight(); };
  }, []);
  useEffect(() => {
    const flight = recipeFlight.current;
    if (flight && !sameRecipeFlightScope(flight.scope, currentRecipeFlightScope)) cancelRecipeFlight();
    setRecipeOpenError(null);
  }, [token, email, currentRecipeFlightScope.route]);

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
        if (typeof value.owner === "string" && recipeOwner(value.owner) === recipeOwner(savedEmail || "anonymous") && value.recipe?.title && value.source?.mode) {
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
        if (!active || !currentActor(token, recipeOwner(email))) return;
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
        if (!active || !currentActor(token, recipeOwner(email))) return;
        if (caught instanceof ApiError && (caught.status === 401 || caught.code === "EMAIL_NOT_VERIFIED")) {
          startSessionRecovery(token, caught.code === "EMAIL_NOT_VERIFIED" ? "verification" : "expired");
        } else {
          setHistoryError("Не удалось загрузить профиль и историю. Проверьте соединение и повторите загрузку.");
        }
      })
      .finally(() => { if (active && currentActor(token, recipeOwner(email))) setHistoryLoading(false); });
    api<unknown>("/api/admin/operations?period=today", { signal: controller.signal }, token)
      .then(() => { if (active && currentActor(token, recipeOwner(email))) setCanViewAnalytics(true); })
      .catch(() => { if (active && currentActor(token, recipeOwner(email))) setCanViewAnalytics(false); });
    return () => { active = false; controller.abort(); };
  }, [token, accountRefresh]);

  async function refreshAnalytics() {
    if (!token) return;
    const owner = recipeOwner(email), expectedToken = token;
    try { await api<unknown>("/api/admin/operations?period=today", {}, token); if (currentActor(expectedToken, owner)) setCanViewAnalytics(true); }
    catch { if (currentActor(expectedToken, owner)) setCanViewAnalytics(false); }
  }

  const pendingIdeaFocus = useRef<string | null>(null);
  useEffect(() => {
    if (pendingIdeaFocus.current !== token) { pendingIdeaFocus.current = null; return; }
    if (view !== "form") return;
    pendingIdeaFocus.current = null;
    document.getElementById("recipe-wishes")?.focus({ preventScroll: true });
  }, [view, token]);

  function startPersonalIdea() {
    if (!token || loading) return;
    try { if (window.sessionStorage.getItem("smartbite-token") !== token) return; }
    catch { return; }
    setDescription(personalRecipeIdeaWishes(description, preferences, context));
    setPreferences(""); setContext(""); setMode("preferences");
    setError(""); setNotice("Проверьте пожелания: при подборе применятся текущие настройки профиля. Продукты, исключения и сложность сохранены.");
    pendingIdeaFocus.current = token;
    setView("form");
  }

  function openMyFeedback() {
    if (!token) return;
    try { if (window.sessionStorage.getItem("smartbite-token") !== token) return; }
    catch { return; }
    setFeedbackOpen(null);
    router.push("/feedback");
  }

  function repeatFeedbackLogin(owner: string) {
    if (!owner || owner !== token) return;
    try { if (window.sessionStorage.getItem("smartbite-token") !== owner) return; }
    catch { return; }
    clearAccount(false, "/feedback");
    setError("");
    setAccountOpen(true);
  }

  function newFeedbackFromHistory() {
    if (!token) return;
    try { if (window.sessionStorage.getItem("smartbite-token") !== token) return; }
    catch { return; }
    setFeedbackOpen("feedback");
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
    const flight = beginRecipeFlight();
    if (!flight) return;
    invalidateRecipeSave();
    setError("");
    setNotice("");
    setLoading(true);
    let feedbackFlight: typeof lastGeneration.current = null;
    try {
      const payload = requestPayload();
      const endpoint = token ? "/api/recipes/generate" : "/api/v1/recipes/generate";
      feedbackFlight = { owner: token, context: { input: { ...payload }, occurredAt: new Date().toISOString() } };
      lastGeneration.current = feedbackFlight;
      flight.feedback = feedbackFlight;
      if (mode === "from_products" && !products.trim()) { setError("Добавьте хотя бы один продукт.", false); return; }
      if ((payload.description?.length ?? 0) > 1000) { setError("Сократите пожелания до 1000 символов.", false); return; }
      const result = await api<Recipe>(endpoint, {
        method: "POST",
        body: JSON.stringify(payload), signal: flight.controller.signal,
      }, token || undefined);
      if (!recipeFlightCurrent(flight)) return;
      editionFocus.current = "recipe";
      resetRecipeSections();
      rememberResult(result, requestAfterGeneration(payload, result));
      window.scrollTo({ top: 0, behavior: "auto" });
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
      if (!recipeFlightCurrent(flight)) return;
      if (caught instanceof ApiError && feedbackFlight && lastGeneration.current === feedbackFlight) {
        lastGeneration.current.context = { ...lastGeneration.current.context,
          requestId: caught.requestId, errorCode: caught.code || undefined, status: caught.status };
      }
      showGenerationError(caught, "Не удалось получить ответ от сервиса подбора. Попробуйте ещё раз.");
    } finally {
      finishRecipeFlight(flight);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await generateRecipe();
  }

  function resetRecipeSections() {
    setRecipeSection("cooking");
    setRefinement("adjust");
  }

  function selectRecipeSection(section: RecipeSection) {
    setRecipeSection(section);
  }

  async function completeAuthentication(result: { access_token: string; email: string }) {
    cancelRecipeFlight();
    invalidateRecipeSave();
    window.sessionStorage.setItem("smartbite-token", result.access_token);
    window.sessionStorage.setItem("smartbite-email", result.email);
    setNeedsVerification(false);
    setToken(result.access_token);
    setEmail(result.email);
    setAccountOpen(false);
    const owner = recipeOwner(result.email);
    const previous = recoveryContext.current;
    if (previous && previous.owner !== owner) {
      if (pendingRecipeImport(window.sessionStorage, previous.owner)) window.sessionStorage.removeItem("smartbite-current");
      recoveryContext.current = null; setSessionRecovery(null);
    }
    const pending = pendingRecipeImport(window.sessionStorage, result.email);
    if (pending && !recoveryContext.current) {
      recoveryContext.current = copyRecovery({ owner, recipe: pending.recipe, source: pending.source,
        route: "/recipes/current", editReturn: null, draft: null, notes: EMPTY_RECOVERY_NOTES });
    }
    if (recoveryContext.current?.owner === owner) {
      setSessionRecovery({ owner, reason: "pending" });
      setNotice("Вы вошли. При желании восстановите прежний запрос. Сохранение и генерация автоматически не повторяются.");
    } else setNotice("Вы вошли в аккаунт.");
  }

  function startSessionRecovery(rejectedToken: string, reason: SessionRejection["reason"]) {
    if (!saveAlive.current || !token || token !== rejectedToken) return;
    const owner = recipeOwner(email);
    try {
      if (window.sessionStorage.getItem("smartbite-token") !== token
        || recipeOwner(window.sessionStorage.getItem("smartbite-email") || "") !== owner) return;
    } catch { return; }
    if (!owner) { clearAccount(); setAccountOpen(true); return; }
    if (recoveryContext.current?.owner !== owner) {
      const snapshot: RecoveryContext = { owner, route: recoveryRoute(pathname, searchParams.toString(), editingRequest),
        editReturn: editReturnHref, recipe, source: recipeRequest,
        profileDraft: view === "profile" && profileDraft.current?.owner === owner ? profileDraft.current.value : null,
        draft: { mode, products, description, preferences, exclusions: requestExclusions,
          minimum: difficultyMin, maximum: difficultyMax, equipment, context, provider, aiReview },
        notes: { review, liked, suitable, taste: tasteScore, clarity: clarityScore, instruction, refinement, section: recipeSection } };
      try { recoveryContext.current = copyRecovery(snapshot); }
      catch { recoveryContext.current = copyRecovery({ ...snapshot, recipe: null, source: null, profileDraft: null, notes: EMPTY_RECOVERY_NOTES }); }
    }
    clearAccount(true, "/", true);
    setEmail(email); setSessionRecovery({ owner, reason });
    setNeedsVerification(reason === "verification"); setAccountOpen(true);
    setNotice(reason === "verification" ? "Подтвердите почту для продолжения. Прежний запрос можно восстановить после входа."
      : "Сессия завершилась. Войдите снова, чтобы восстановить прежний запрос.");
  }

  function discardSessionRecovery() {
    recoveryFlight.current?.controller.abort(); recoveryFlight.current = null;
    recoveryContext.current = null; setSessionRecovery(null); setRestoringSession(false);
  }

  function onProfileDraftChange(value: ProfileEditorDraft | null) {
    const owner = recipeOwner(email);
    if (!currentActor(token, owner)) return;
    profileDraft.current = value ? { owner, value } : null;
    if (recoveryFlight.current) {
      recoveryFlight.current.controller.abort(); recoveryFlight.current = null; setRestoringSession(false);
      setNotice("Профиль изменён. Восстановление отменено; его можно повторить вручную.");
    }
  }

  async function restoreSessionContext() {
    const saved = recoveryContext.current;
    if (!saved || saved.owner !== recipeOwner(email) || !token || historyLoading || profileData.email !== email
      || loading || recipeAction || recoveryFlight.current || !saveAlive.current) return;
    const flight = { controller: new AbortController(), token, signature: currentRecoverySignature };
    const current = () => {
      try { return saveAlive.current && recoveryFlight.current === flight && !flight.controller.signal.aborted
        && recoverySignature.current === flight.signature && recoveryContext.current === saved
        && window.sessionStorage.getItem("smartbite-token") === token
        && recipeOwner(window.sessionStorage.getItem("smartbite-email") || "") === saved.owner; }
      catch { return false; }
    };
    recoveryFlight.current = flight;
    try { if (!current()) { recoveryFlight.current = null; return; } } catch { recoveryFlight.current = null; return; }
    setRestoringSession(true); setNotice("");
    let restored: Recipe | null = null, blocked = false;
    try {
      if (saved.recipe && saved.source) {
        try {
          const value = saved.recipe.id != null
            ? await api<unknown>("/api/recipes/" + saved.recipe.id, { signal: flight.controller.signal }, token)
            : await api<unknown>("/api/recipes/recheck", { method: "POST", signal: flight.controller.signal,
              body: recipeImportBody(saved.recipe, saved.source) }, token);
          if (!current()) return;
          restored = checkedRecoveryRecipe(saved.recipe, saved.source, value);
        } catch (error) {
          if (!current()) return;
          if (error instanceof ApiError && [404, 410, 422].includes(error.status)) blocked = true;
          else throw error;
        }
      }
      if (!current()) return;
      const hasCurrentInput = !!recipe || !!products.trim() || !!description.trim() || !!preferences.trim()
        || !!context.trim() || !!requestExclusions.trim() || !!instruction.trim() || !!review.trim() || !!profileDraft.current;
      if (hasCurrentInput && (!window.confirm("Восстановить несохранённые данные? Текущий ввод будет заменён.") || !current())) return;
      if (restored && saved.source) {
        const pending = pendingRecipeImport(window.sessionStorage, email);
        if (!pending || recipeImportBody(pending.recipe, pending.source) !== recipeImportBody(restored, saved.source)) {
          window.sessionStorage.setItem("smartbite-current", JSON.stringify({ recipe: restored, source: saved.source, owner: email }));
        }
      }
      recoveryFlight.current = null; setRestoringSession(false);
      recoveryContext.current = null; setSessionRecovery(null);
      setRecipe(restored); setRecipeRequest(restored ? saved.source : null);
      setRecoveredProfileDraft(saved.profileDraft ?? null);
      if (saved.draft) {
        const draft = saved.draft;
        setMode(draft.mode); setProducts(draft.products); setDescription(draft.description); setPreferences(draft.preferences);
        setRequestExclusions(draft.exclusions); setDifficultyMin(draft.minimum); setDifficultyMax(draft.maximum);
        setEquipment(draft.equipment); setContext(draft.context); setProvider(draft.provider); setAiReview(draft.aiReview);
      } else if (restored && saved.source) restoreForm(restored, saved.source);
      if (restored) {
        const notes = saved.notes;
        setReview(notes.review); setLiked(notes.liked); setSuitable(notes.suitable); setTasteScore(notes.taste); setClarityScore(notes.clarity);
        setInstruction(notes.instruction); setRefinement(notes.refinement); setRecipeSection(notes.section); setRatingSaved(false);
      }
      setEditReturnHref(saved.editReturn);
      const destination = blocked && saved.route.startsWith("/recipes/") ? "/" : saved.route;
      // Состав уже прочитан заново; следующий переход не должен повторно сбросить локальный отзыв и комментарий.
      restoredRecipeRead.current = restored?.id && pathname !== destination.split("?", 1)[0]
        ? { token, id: restored.id } : null;
      router.push(destination);
      setNotice(blocked ? "Запрос восстановлен. Прежний рецепт удалён или не проходит текущие проверки и не показан. Можно изменить условия и подобрать новый."
        : "Прежний контекст восстановлен. Отправьте нужное действие вручную.");
    } catch {
      if (current()) setNotice("Не удалось проверить прежний рецепт. Контекст сохранён в памяти; повторите восстановление позже.");
    } finally {
      if (recoveryFlight.current === flight) { recoveryFlight.current = null; setRestoringSession(false); }
      flight.controller.abort();
    }
  }

  async function saveProfile() {
    if (!token) return;
    const owner = recipeOwner(email), expectedToken = token;
    if (!currentActor(expectedToken, owner)) return;
    setError("");
    setProfileError("");
    setLoading(true);
    try {
      const saved = await api<ProfileData>("/api/profile", {
        method: "PUT",
        body: JSON.stringify({ preferences: splitPreferences(profilePreferences), exclusions: splitPreferences(profileExclusions) }),
      }, token);
      if (!currentActor(expectedToken, owner)) return;
      setProfileData(saved);
      setProfilePreferences(saved.preferences.join(", "));
      setProfileExclusions(saved.exclusions.join(", "));
      window.localStorage.setItem(`smartbite-profile-setup:${email}`, "done");
      setProfileSetup(false);
      setAccountOpen(false);
      setNotice("Профиль обновлён. Предпочтения и исключения будут учитываться при каждом подборе.");
    } catch (caught) {
      if (currentActor(expectedToken, owner)) setProfileError(caught instanceof Error ? caught.message : "Не удалось сохранить профиль.");
    } finally {
      if (currentActor(expectedToken, owner)) setLoading(false);
    }
  }

  function skipProfileSetup() {
    window.localStorage.setItem(`smartbite-profile-setup:${email}`, "done");
    setProfileSetup(false);
    setAccountOpen(false);
    setNotice("Профиль можно заполнить или изменить в любой момент.");
  }

  function clearAccount(preservePending = false, destination: "/" | "/feedback" = "/", preserveRecovery = false) {
    setLoading(false); setRecipeAction(false); profileDraft.current = null; setRecoveredProfileDraft(null);
    restoredRecipeRead.current = null;
    recoveryFlight.current?.controller.abort(); recoveryFlight.current = null; setRestoringSession(false);
    if (!preserveRecovery) { recoveryContext.current = null; setSessionRecovery(null); }
    cancelRecipeFlight();
    const pending = preservePending && pendingRecipeImport(window.sessionStorage, email);
    invalidateRecipeSave();
    window.sessionStorage.removeItem("smartbite-token");
    window.sessionStorage.removeItem("smartbite-email");
    setToken(""); setEmail("");
    setHistory([]);
    setHistoryLoading(false);
    setHistoryError("");
    setEditReturnHref(null);
    setRecipe(null);
    setRecipeRequest(null);
    if (destination === "/" && !preserveRecovery) setView("form");
    setMode("from_products");
    setEquipment([]);
    setDifficultyMin(1);
    setDifficultyMax(5);
    setPreferences("");
    setProfilePreferences("");
    setProfileError("");
    setProfileData(EMPTY_PROFILE);
    setAiReview(false); setProvider("default"); setTasteScore(null); setClarityScore(null);
    if (!pending) window.sessionStorage.removeItem("smartbite-current");
    if (!preserveRecovery) router.push(destination);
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
    cancelRecipeOpen();
    invalidateRecipeSave();
    try { await api<void>("/api/auth/logout", { method: "POST" }, token); } catch { /* Локальная сессия всё равно удаляется. */ }
    clearAccount(true);
    setNotice("Вы вышли из аккаунта.");
  }

  async function saveRating() {
    if (!recipe?.id || !token) return;
    const attempt = beginRecipeAction(); if (!attempt) return;
    setError("");
    try {
      const updated = await api<HistoryItem>(`/api/recipes/${recipe.id}/rating`, {
        method: "PUT", signal: attempt.signal,
        body: JSON.stringify({ liked, suitable, review: review.trim() || null, taste_score: tasteScore, clarity_score: clarityScore }),
      }, token);
      if (!attempt.current()) return;
      setRecipe((previous) => retainPresentation(updated, previous));
      setHistory((items) => updateHistory(items, updated));
      setRatingSaved(true);
      setNotice("Оценка сохранена.");
    } catch (caught) { if (attempt.current()) setError(caught instanceof Error ? caught.message : "Не удалось сохранить оценку."); }
    finally { attempt.finish(); }
  }

  async function refineRecipe(scope: Refinement | "replace") {
    const comment = refinementInstruction(scope, scope === "replace" ? "" : instruction);
    if (!recipe || !recipeRequest || !comment) return;
    const flight = beginRecipeFlight();
    if (!flight) return;
    const feedbackFlight = { owner: token, context: { input: { ...recipeRequest, instruction: comment },
      occurredAt: new Date().toISOString() } as FeedbackContext };
    lastGeneration.current = feedbackFlight;
    flight.feedback = feedbackFlight;
    invalidateRecipeSave();
    setError("");
    setNotice("");
    setLoading(true);
    const reviewEnabled = scope === "replace" ? recipeRequest.ai_review_enabled ?? aiReview : aiReview;
    try {
      const updated = recipe.id && token
        ? await api<Recipe>(`/api/recipes/${recipe.id}/refine`, {
          method: "POST", signal: flight.controller.signal,
          body: JSON.stringify({ scope, instruction: comment, difficulty: recipeRequest.difficulty, difficulty_min: recipeRequest.difficulty_min, difficulty_max: recipeRequest.difficulty_max, equipment: recipeRequest.equipment, request_context: recipeRequest.request_context, provider: recipeRequest.provider, ai_review_enabled: reviewEnabled }),
        }, token)
        : await api<Recipe>(token ? "/api/recipes/refine-transient" : "/api/v1/recipes/refine", {
          method: "POST", signal: flight.controller.signal,
          body: JSON.stringify({
            scope, instruction: comment, source: { ...recipeRequest, ai_review_enabled: reviewEnabled },
            recipe: {
              title: recipe.title, ingredients: recipe.ingredients, steps: recipe.steps,
              preparation_time_minutes: recipe.preparation_time_minutes,
              missing_products: recipe.missing_products,
              estimated_difficulty: recipe.estimated_difficulty ?? null,
            },
          }),
        }, token || undefined);
      if (!recipeFlightCurrent(flight)) return;
      resetRecipeSections();
      rememberResult(updated, recipeRequest);
      window.scrollTo({ top: 0, behavior: "auto" });
      setInstruction("");
      setRatingSaved(false);
      setLiked(null);
      setSuitable(null);
      setTasteScore(null); setClarityScore(null);
      setReview("");
      setShareMessage("");
      setShareLink("");
      if (updated.id && token) setHistory((items) => updateHistory(items, updated as HistoryItem));
    } catch (caught) {
      if (!recipeFlightCurrent(flight)) return;
      if (caught instanceof ApiError && lastGeneration.current === feedbackFlight) {
        feedbackFlight.context = { ...feedbackFlight.context, requestId: caught.requestId,
          errorCode: caught.code || undefined, status: caught.status };
      }
      showGenerationError(caught, scope === "replace"
        ? "Не удалось получить другой вариант. Попробуйте ещё раз."
        : "Не удалось получить ответ на уточнение. Попробуйте ещё раз.");
    }
    finally { finishRecipeFlight(flight); }
  }

  async function saveDifficulty(value: number | null) {
    const scope = currentSaveScope;
    if (!recipe?.id || !token || loading || recipeAction || saveRequest.current || !saveAlive.current
      || !sameRecipeSaveScope(saveScope.current, scope) || !storedRecipeSaveOwner(scope)) return;
    const attempt = { controller: new AbortController(), revision: saveRevision.current };
    saveRequest.current = attempt;
    const current = () => saveAlive.current && saveRequest.current === attempt
      && saveRevision.current === attempt.revision && !attempt.controller.signal.aborted
      && sameRecipeSaveScope(saveScope.current, scope) && storedRecipeSaveOwner(scope);
    setRecipeAction(true);
    try {
      const updated = await api<HistoryItem>(`/api/recipes/${recipe.id}/difficulty`, {
        method: "PUT", body: JSON.stringify({ personal_difficulty: value }), signal: attempt.controller.signal,
      }, token);
      if (!current() || updated.id !== recipe.id) return;
      setRecipe((previous) => previous?.id === updated.id ? retainPresentation(updated, previous) : previous);
      setHistory((items) => updateHistory(items, updated));
      setNotice(value == null ? "Возвращена исходная оценка сложности." : "Ваша оценка сложности сохранена.");
    } finally {
      if (saveRequest.current === attempt) {
        saveRequest.current = null;
        if (saveAlive.current) setRecipeAction(false);
      }
    }
  }

  async function shareRecipe() {
    if (!recipe?.id || !token) return;
    const attempt = beginRecipeAction(); if (!attempt) return;
    setError("");
    setShareMessage("");
    try {
      const result = await api<{ share_url: string }>(`/api/recipes/${recipe.id}/share`, { method: "POST", signal: attempt.signal }, token);
      if (!attempt.current()) return;
      const shareToken = new URL(result.share_url).pathname.split("/").pop();
      if (!shareToken) throw new Error("Сервис не вернул ссылку на рецепт.");
      const publicUrl = `${window.location.origin}/shared/${encodeURIComponent(shareToken)}`;
      setShareLink(publicUrl);
      try {
        await navigator.clipboard.writeText(publicUrl);
        if (attempt.current()) setShareMessage("Ссылка скопирована. По ней можно открыть рецепт без входа.");
      } catch {
        if (attempt.current()) setShareMessage("Ссылку можно скопировать вручную:");
      }
    } catch (caught) { if (attempt.current()) setError(caught instanceof Error ? caught.message : "Не удалось создать ссылку."); }
    finally { attempt.finish(); }
  }

  async function saveRecipe() {
    const scope = currentSaveScope;
    if (!recipe || !recipeRequest || !token || !scope.owner || recipeAction || loading
      || !saveAlive.current || saveRequest.current || saveRevision.current !== renderedSaveRevision
      || !sameRecipeSaveScope(saveScope.current, scope) || !storedRecipeSaveOwner(scope)) return;
    const controller = new AbortController();
    const flight = { controller, revision: renderedSaveRevision };
    saveRequest.current = flight;
    const current = () => saveAlive.current && !controller.signal.aborted
      && saveRevision.current === flight.revision && sameRecipeSaveScope(saveScope.current, scope)
      && storedRecipeSaveOwner(scope);
    setError(""); setNotice(""); setRecipeAction(true);
    let importKey = "";
    try {
      let saved: HistoryItem;
      if (recipe.id != null) {
        if (!Number.isSafeInteger(recipe.id) || recipe.id <= 0) throw new Error("Некорректный номер рецепта.");
        saved = await api<HistoryItem>("/api/recipes/" + recipe.id + "/save", {
          method: "PUT", signal: controller.signal,
        }, token);
      } else {
        const operation = prepareRecipeImport(window.sessionStorage, recipe, recipeRequest, scope.owner,
          () => crypto.randomUUID(), visibleDeletedImport?.key);
        importKey = operation.key;
        if (visibleDeletedImport) setDeletedImport(null);
        if (!current()) return;
        saved = await api<HistoryItem>("/api/recipes/import", {
          method: "POST", body: operation.body, headers: { "Idempotency-Key": importKey }, signal: controller.signal,
        }, token);
      }
      if (!current()) return;
      if (!Number.isSafeInteger(saved?.id) || saved.id <= 0 || typeof saved.is_saved !== "boolean")
        throw new Error("Не удалось подтвердить сохранение. Повторите попытку с тем же рецептом.");
      rememberResult(saved, recipeRequest);
      setHistory((items) => updateHistory(items, saved));
      setNotice(saved.is_saved ? "Рецепт добавлен в книгу."
        : "Рецепт уже есть в истории, но сейчас не в избранном. Нажмите «Сохранить в книгу», чтобы добавить его.");
    } catch (caught) {
      if (!current()) return;
      if (caught instanceof ApiError && caught.code === "IMPORT_DELETED" && importKey) {
        setDeletedImport({ scope, key: importKey });
        setError("Сохранённая копия была удалена. Если хотите вернуть этот рецепт, нажмите «Сохранить новую копию».");
      } else if (caught instanceof ApiError && caught.code === "IMPORT_KEY_CONFLICT") {
        setError("Не удалось подтвердить сохранение. Проверьте историю и избранное перед следующей попыткой.");
      } else if (caught instanceof ApiError && caught.status === 401) {
        startSessionRecovery(token, "expired");
      } else setError(caught instanceof Error ? caught.message : "Не удалось сохранить рецепт.");
    } finally {
      if (saveRequest.current === flight) {
        saveRequest.current = null;
        if (current()) setRecipeAction(false);
      }
    }
  }

  async function removeFromFavorites() {
    if (!recipe?.id || !recipeRequest || !token) return;
    const attempt = beginRecipeAction(); if (!attempt) return;
    setError("");
    try {
      const updated = await api<HistoryItem>(`/api/recipes/${recipe.id}/save`, { method: "DELETE", signal: attempt.signal }, token);
      if (!attempt.current()) return;
      rememberResult(updated, recipeRequest);
      setHistory((items) => updateHistory(items, updated));
      setNotice("Рецепт убран из избранного. В истории он останется.");
    } catch (caught) { if (attempt.current()) setError(caught instanceof Error ? caught.message : "Не удалось изменить избранное."); }
    finally { attempt.finish(); }
  }

  async function deleteRecipe() {
    if (!recipe?.id || !token || !window.confirm("Удалить рецепт из истории и книги? Его публичная ссылка тоже перестанет работать.")) return;
    const attempt = beginRecipeAction(); if (!attempt) return;
    setError("");
    try {
      await api<void>(`/api/recipes/${recipe.id}`, { method: "DELETE", signal: attempt.signal }, token);
      if (!attempt.current()) return;
      setHistory((items) => items.filter((item) => item.id !== recipe.id));
      setRecipe(null);
      window.sessionStorage.removeItem("smartbite-current");
      setView("library");
      setShareMessage("");
      setShareLink("");
      setNotice("Рецепт удалён из истории и книги.");
    } catch (caught) { if (attempt.current()) setError(caught instanceof Error ? caught.message : "Не удалось удалить рецепт."); }
    finally { attempt.finish(); }
  }

  async function openHistory(item: HistoryItem, returnTo?: string) {
    const flight = token ? beginRecipeFlight("open") : null;
    if (!flight) return;
    setError("");
    setRecipeOpenError(null);
    setLoading(true);
    try {
      const current = await api<HistoryItem>(`/api/recipes/${item.id}`, { signal: flight.controller.signal }, flight.scope.token);
      if (!recipeFlightCurrent(flight)) return;
      loadRecipe(current);
      editionFocus.current = "recipe";
      rememberResult(current, requestFromRecipe(current), libraryReturn(returnTo ?? null));
    } catch (caught) {
      if (recipeFlightCurrent(flight)) {
        setRecipeOpenError({
          scope: flight.scope,
          message: caught instanceof Error ? caught.message : "Не удалось открыть рецепт.",
        });
      }
    } finally { finishRecipeFlight(flight); }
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
  function loadRecipe(current: Recipe, keepDraft = false) {
    const source = requestFromRecipe(current);
    setRecipe((previous) => retainPresentation(current, previous)); setRecipeRequest(source);
    if (!keepDraft) {
      resetRecipeSections();
      restoreForm(current, source);
    }
    setLiked(current.liked ?? null); setSuitable(current.suitable ?? null); setReview(current.review ?? "");
    setTasteScore(current.taste_score ?? null); setClarityScore(current.clarity_score ?? null);
    setRatingSaved(false); setShareMessage(""); setShareLink(""); setInstruction("");
  }
  useEffect(() => {
    const checked = restoredRecipeRead.current;
    restoredRecipeRead.current = null;
    if (!authReady || !pathname.startsWith("/recipes/")) return;
    const id = pathname.split("/").pop();
    if (id === "current" || !token || !id) return;
    if (checked?.token === token && checked.id === Number(id)) return;
    let active = true;
    // Повторное чтение только что показанного рецепта не должно затирать черновик.
    const keepDraft = recipe?.id === Number(id) && recipeRequest !== null;
    setLoading(true); setError("");
    api<HistoryItem>(`/api/recipes/${encodeURIComponent(id)}`, {}, token)
      .then((current) => { if (active) loadRecipe(current, keepDraft); })
      .catch((caught) => { if (active) { setRecipe(null); setError(caught instanceof Error ? caught.message : "Не удалось открыть рецепт."); } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [pathname, token, authReady]);

  const recipeMatchesRoute = !!recipe && (pathname === "/recipes/current"
    || !pathname.startsWith("/recipes/") || recipe.id === Number(pathname.split("/").pop()));

  useEffect(() => {
    const target = editionFocus.current;
    if (target === null) return;
    if (target === "recipe" ? view !== "recipe" || !recipeMatchesRoute : view !== "form") return;
    editionFocus.current = null;
    document.getElementById(target === "request" ? "request-title" : "recipe-title")?.focus({ preventScroll: true });
  }, [recipe, recipeMatchesRoute, view]);

  function editRequest() {
    editionFocus.current = "request";
    invalidateRecipeSave();
    setEditReturnHref(pathname + (returnToLibrary ? `?return_to=${encodeURIComponent(returnToLibrary)}` : ""));
    router.push("/?edit=request");
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  function openCurrentRecipe() {
    if (!editingRequest || !editReturnHref) return;
    editionFocus.current = "recipe";
    invalidateRecipeSave();
    setEditReturnHref(null);
    setError("");
    router.push(editReturnHref);
  }

  function closeMobileMenu() {
    if (!mobileMenuOpen) return;
    setMobileMenuOpen(false);
    mobileMenuButton.current?.focus();
  }

  function openRequestFromMenu() {
    closeMobileMenu();
    setEditReturnHref(null);
  }

  const wishes = preferences || context ? combineRecipeWishes(description, preferences, context) : description;
  const cookingWishes = preferences ? combineRecipeWishes("", preferences, context) : context;
  const readingDifficulty = recipe ? effectiveDifficulty(recipe) : null;
  const requestField = mode === "from_products" ? "request-products" : "recipe-wishes";
  const requestExamples = mode === "from_products"
    ? ["Картофель, яйца, зелень", "Рис, курица, морковь"]
    : ["Завтрак за 10 минут", "Ужин на двоих"];

  function useRequestExample(example: string) {
    if ((mode === "from_products" ? products : wishes).trim()) return;
    if (mode === "from_products") setProducts(example);
    else { setDescription(example); setPreferences(""); setContext(""); }
    document.getElementById(requestField)?.focus({ preventScroll: true });
  }

  function changeRequestMode(next: Mode) {
    setMode(next);
    if (next === "from_products" && requestPanel === "products") setRequestPanel(null);
  }

  function toggleRequestPanel(panel: RequestPanel) {
    setRequestPanel((previous) => previous === panel ? null : panel);
  }

  function editCookingWishes(value: string) {
    setContext(value);
    setPreferences("");
  }

  function appendCookingWish(preset: string) {
    if (cookingWishes.split("\n").some((line) => line.trim().toLocaleLowerCase("ru") === preset.toLocaleLowerCase("ru"))) return;
    const next = cookingWishes.trimEnd() ? cookingWishes.trimEnd() + "\n" + preset : preset;
    if (next.length <= REQUEST_WISHES_LIMIT) editCookingWishes(next);
  }

  return (
    <div className="page-shell journal-shell workspace-shell" data-theme={theme} data-design={DEFAULT_DESIGN} data-sidebar-expanded={sidebarExpanded}>
      <SkipLink contentId="workspace-main" />
      <header className="workspace-sidebar" data-mobile-open={mobileMenuOpen}
        onKeyDown={(event) => { if (event.key === "Escape" && mobileMenuOpen) closeMobileMenu(); }}>
        <div className="workspace-sidebar-heading">
          <Link className="brand workspace-brand" href="/" aria-label="SmartBite — главная" onClick={openRequestFromMenu} onNavigate={cancelRecipeOpen}>
            <span className="workspace-brand-short" aria-hidden="true">SB</span>
            <span className="brand-name workspace-brand-full" aria-hidden="true">SmartBite</span>
          </Link>
          <button className="workspace-sidebar-toggle workspace-desktop-toggle" type="button"
            aria-label={sidebarExpanded ? "Свернуть меню" : "Развернуть меню"} aria-controls="workspace-menu" aria-expanded={sidebarExpanded}
            title={sidebarExpanded ? "Свернуть меню" : "Развернуть меню"} onClick={() => setSidebarExpanded((open) => !open)}>
            <WorkspaceIcon name={sidebarExpanded ? "collapse" : "expand"} />
          </button>
          <button ref={mobileMenuButton} className="workspace-sidebar-toggle workspace-mobile-toggle" type="button"
            aria-controls="workspace-menu" aria-expanded={mobileMenuOpen} onClick={() => setMobileMenuOpen((open) => !open)}>
            <WorkspaceIcon name="menu" /> Меню
          </button>
        </div>
        <div className="workspace-menu" id="workspace-menu">
          <nav className="workspace-nav" aria-label="Основные разделы">
            <Link className="workspace-nav-item" href="/" aria-current={view === "form" ? "page" : undefined} onClick={openRequestFromMenu} onNavigate={cancelRecipeOpen}
              aria-label="Подобрать" data-tip="Подобрать"><WorkspaceIcon name="cook" /><span>Подобрать</span></Link>
            {token && <>
              <Link className="workspace-nav-item" href={favoritesHref} aria-current={pathname === "/favorites" ? "page" : undefined} onClick={closeMobileMenu} onNavigate={cancelRecipeOpen}
                aria-label="Избранное" data-tip="Избранное"><WorkspaceIcon name="book" /><span>Избранное</span></Link>
              <Link className="workspace-nav-item" href={historyHref} aria-current={pathname === "/history" ? "page" : undefined} onClick={closeMobileMenu} onNavigate={cancelRecipeOpen}
                aria-label="История" data-tip="История"><WorkspaceIcon name="history" /><span>История</span></Link>
              <Link className="workspace-nav-item" href="/profile" aria-current={view === "profile" ? "page" : undefined} onClick={closeMobileMenu} onNavigate={cancelRecipeOpen}
                aria-label="Мой профиль" data-tip="Мой профиль"><WorkspaceIcon name="profile" /><span>Мой профиль</span></Link>
            </>}
            {!token && <button className="workspace-nav-item" type="button" disabled={loading}
              onClick={() => { closeMobileMenu(); setError(""); setAccountOpen(true); }}
              aria-label="Войти" data-tip="Войти"><WorkspaceIcon name="login" /><span>Войти</span></button>}
          </nav>
          <div className="workspace-sidebar-actions">
            {token && canViewAnalytics && <button className="workspace-nav-item" type="button"
              onClick={() => { closeMobileMenu(); setAnalyticsOpen(true); void refreshAnalytics(); }}
              aria-label="Аналитика" data-tip="Аналитика"><WorkspaceIcon name="analytics" /><span>Аналитика</span></button>}
            <button className="workspace-nav-item" type="button" onClick={() => { closeMobileMenu(); setFeedbackOpen("feedback"); }}
              aria-label="Обратная связь" data-tip="Обратная связь"><WorkspaceIcon name="feedback" /><span>Обратная связь</span></button>
            <button className="workspace-nav-item" type="button" onClick={toggleTheme}
              aria-label={theme === "day" ? "Включить ночную расцветку" : "Включить дневную расцветку"}
              data-tip={theme === "day" ? "Ночная тема" : "Дневная тема"}>
              <WorkspaceIcon name={theme === "day" ? "moon" : "sun"} /><span>{theme === "day" ? "Ночная тема" : "Дневная тема"}</span>
            </button>
          </div>
        </div>
      </header>
      {feedbackOpen && <FeedbackDialog token={token || undefined}
        context={lastGeneration.current?.owner === token ? lastGeneration.current.context : undefined}
        initialKind={feedbackOpen} onClose={() => setFeedbackOpen(null)} onViewReports={token ? openMyFeedback : undefined} />}

      <div className="workspace-content">
      <main id="workspace-main" tabIndex={-1} className="main-content">
      {sessionRecovery && <section className="session-recovery" aria-label="Восстановление после входа">
        <p>{token && sessionRecovery.owner === recipeOwner(email)
          ? "Можно вернуть прежний запрос, рецепт и несохранённые поля профиля. Проверьте данные перед повторным сохранением."
          : "Для восстановления данных войдите в тот же аккаунт."}</p>
        <div className="recipe-actions">
          {token ? <button className="button button-outline" type="button"
            disabled={restoringSession || historyLoading || profileData.email !== email || loading || recipeAction}
            onClick={() => void restoreSessionContext()}>{restoringSession ? "Проверяем данные…" : "Восстановить данные"}</button>
            : <button className="button button-outline" type="button" onClick={() => setAccountOpen(true)}>Войти снова</button>}
          {token && historyError && <button className="text-button" type="button" disabled={historyLoading}
            onClick={() => setAccountRefresh(value => value + 1)}>Повторить загрузку профиля</button>}
          <button className="text-button" type="button" onClick={discardSessionRecovery}>Не восстанавливать</button>
        </div>
      </section>}
      {analyticsOpen && token && canViewAnalytics && <section className="analytics-panel" aria-label="Аналитика SmartBite">
        <div className="analytics-title"><div><p className="section-overline">СВОДКА</p><h2>Как пользуются SmartBite</h2></div><button className="text-button" onClick={() => setAnalyticsOpen(false)}>Закрыть</button></div>
        <OperationsReport token={token} />
      </section>}

      {visibleRecipeOpenError && <div className="error-box" role="alert">{visibleRecipeOpenError}</div>}
      {view === "recipe" && error && !accountOpen && !recipeMatchesRoute && <div className="error-box" role="alert">{error}<button type="button" className="button button-outline problem-report" onClick={() => setFeedbackOpen("problem")}>Сообщить о проблеме</button></div>}
      {view === "help" ? <HelpPage /> : view === "profile" || view === "library" || view === "feedback" || view === "recommendations" || (view === "recipe" && pathname !== "/recipes/current") && !token ? (
        !authReady || historyLoading ? <p role="status">Загружаем личные данные…</p> : !token ? <section className="library-empty"><h1>Войдите в аккаунт</h1><p>Профиль, история, избранное и обращения доступны после входа.</p><button className="button button-primary" onClick={() => setAccountOpen(true)}>Войти</button></section> : view === "feedback" ? <FeedbackReports token={token} onNew={newFeedbackFromHistory} onLogin={repeatFeedbackLogin} /> : view === "profile" ? <ProfilePage profile={profileData} recoveredDraft={recoveredProfileDraft} onDraftChange={onProfileDraftChange} providers={providers} healthContextAvailable={healthContextAvailable} onSave={saveFullProfile} onDelete={deleteFullAccount} onLogout={logout} onViewFeedback={openMyFeedback} loading={loading || profileData.email !== email} /> : view === "recommendations" ? (
          <section aria-labelledby="recommendations-title" className="library-panel">
            <Link href="/favorites" className="button button-outline library-back">← К избранному</Link>
            <h1 id="recommendations-title">Идеи из книги</h1>
            <BookSuggestions token={token} returnTo="/recommendations" onOpen={openHistory} onIdea={startPersonalIdea} />
          </section>
        ) : <RecipeLibrary token={token} kind={pathname === "/favorites" ? "saved" : "history"} onOpen={openHistory} onNew={() => setView("form")} />
      ) : view === "form" ? <div className={`content-grid journal-grid edition-cover show-form${showRecent ? " edition-with-recent" : ""}`} id="top">
        <section className="form-panel" aria-labelledby="request-title">
          <div className="edition-request-heading">
            <div className="edition-art" aria-hidden="true" />
            <h1 id="request-title" tabIndex={-1}>Что приготовим?</h1>
            <p className="edition-intro">Из продуктов дома или по настроению.</p>
            {recipe && editingRequest && <button className="text-button edition-current-link" type="button" onClick={openCurrentRecipe} disabled={loading || recipeAction}>К текущему рецепту →</button>}
          </div>

          <form onSubmit={submit} className="edition-request-form">
            <div className="mode-switch" role="group" aria-label="Способ подбора рецепта">
              <button aria-pressed={mode === "from_products"} className={mode === "from_products" ? "mode-tab active" : "mode-tab"} onClick={() => changeRequestMode("from_products")} type="button"><strong>Из того, что есть</strong></button>
              <button aria-pressed={mode === "preferences"} className={mode === "preferences" ? "mode-tab active" : "mode-tab"} onClick={() => changeRequestMode("preferences")} type="button"><strong>По настроению</strong></button>
            </div>
            {mode === "from_products" ? <label className="field edition-primary-field"><span>Из каких продуктов готовим?</span><textarea id="request-products" value={products} onChange={(event) => setProducts(event.target.value)} placeholder="Картофель, яйца, зелень…" rows={2} maxLength={4000} required /></label> :
              <label className="field edition-primary-field"><span>Пожелания к рецепту</span><textarea id="recipe-wishes" value={wishes} maxLength={1000} rows={2} onChange={(event) => { setDescription(event.target.value); setPreferences(""); setContext(""); }} placeholder="Например: неострый ужин на двоих за полчаса" /></label>}
            {!((mode === "from_products" ? products : wishes).trim()) && <div className="edition-examples" role="group" aria-label="Примеры запроса">
              <span>Попробовать:</span>
              {requestExamples.map((example) => <button key={example} type="button" onClick={() => useRequestExample(example)}>{example}</button>)}
            </div>}

            <div className="edition-request-options">
              <div className="edition-option-bar" role="group" aria-label="Дополнить запрос">
                <button type="button" aria-expanded={requestPanel === "restrictions"} aria-controls="request-panel-restrictions" onClick={() => toggleRequestPanel("restrictions")}>
                  Аллергии и ограничения{(requestExclusions.trim() || token && profileExclusions.trim()) && <small>указаны</small>}
                </button>
                <button type="button" aria-expanded={requestPanel === "options"} aria-controls="request-panel-options" onClick={() => toggleRequestPanel("options")}>
                  <span>{mode === "from_products" ? "Пожелания и настройки" : "Настройки"}</span><small>Сложность: {activeDifficulty.toLowerCase()}</small>
                </button>
                {mode === "preferences" && <button type="button" aria-expanded={requestPanel === "products"} aria-controls="request-panel-products" onClick={() => toggleRequestPanel("products")}>
                  Продукты дома{products.trim() && <small>указаны</small>}
                </button>}
              </div>
              <div className="edition-option-panel" id="request-panel-restrictions" hidden={requestPanel !== "restrictions"}>
                <RequestRestrictions value={requestExclusions} onChange={setRequestExclusions} embedded>
                  {token && <p className="profile-exclusion-note"><strong>Из профиля:</strong> {profileExclusions || "ничего не указано"}. <Link href="/profile">Изменить профиль</Link></p>}
                </RequestRestrictions>
                <p className="edition-restriction-notice">Ограниченный словарь не выявляет скрытые ингредиенты и следы аллергенов.</p>
              </div>
              {mode === "preferences" && <div className="edition-option-panel" id="request-panel-products" hidden={requestPanel !== "products"}>
                <label className="field"><span>Что уже есть <em>необязательно</em></span><textarea value={products} onChange={(event) => setProducts(event.target.value)} placeholder="Например: рис, томаты, зелень" rows={2} maxLength={4000} /><small>{PRODUCT_INPUT_HINT}</small></label>
              </div>}
              <div className="edition-option-panel edition-options-body" id="request-panel-options" hidden={requestPanel !== "options"}>
                {token && profilePreferences && <p className="profile-exclusion-note"><strong>Вкусы из профиля:</strong> {profilePreferences}</p>}
                {mode === "from_products" && <div className="edition-secondary-wishes">
                  <label className="field"><span>Пожелания к рецепту <em>необязательно</em></span>
                    <textarea id="cooking-wishes" value={cookingWishes} maxLength={REQUEST_WISHES_LIMIT} onChange={(event) => editCookingWishes(event.target.value)}
                      placeholder="Например: на двоих, без жарки, соус отдельно" rows={2} />
                  </label>
                  <div className="edition-examples" role="group" aria-label="Добавить пожелание">
                    {REQUEST_WISH_PRESETS.map((preset) => <button key={preset} type="button" onClick={() => appendCookingWish(preset)}>{preset}</button>)}
                  </div>
                </div>}
                <div className="edition-setting-grid">
                  <div className="field range-field"><div className="field-title"><span>Сложность</span><strong>{activeDifficulty}</strong></div><DifficultyRange minimum={difficultyMin} maximum={difficultyMax} onChange={(minimum, maximum) => { setDifficultyMin(minimum); setDifficultyMax(maximum); }} /><div className="range-ends"><span>Легко</span><span>Сложно</span></div></div>
                  <div className="field"><label htmlFor="request-provider">Генератор</label><select id="request-provider" value={provider} onChange={(event) => setProvider(event.target.value as ProviderName)}>{providers.map((value) => <option key={value.id} value={value.id} disabled={!value.available}>{value.name}{value.available ? "" : " — не подключён"}</option>)}</select></div>
                </div>
                <CookingOptions key={token || "anonymous"} selected={equipment} onChange={setEquipment} />
                <label className="profile-toggle request-review">
                  <span><strong>Дополнительная ИИ-проверка</strong><small>Модель ещё раз проверит рецепт перед показом.</small></span>
                  <input type="checkbox" role="switch" checked={aiReview} onChange={(event) => setAiReview(event.target.checked)} />
                </label>
              </div>
            </div>
            {view === "form" && error && !accountOpen && <div className={reportableError ? "error-box" : "request-note"} role={reportableError ? "alert" : "status"}>{error}<small>Ваш запрос остался в форме.</small>{reportableError && <button type="button" className="button button-outline problem-report" onClick={() => setFeedbackOpen("problem")}>Сообщить о проблеме</button>}</div>}
            <button className="button button-primary submit-button" type="submit" disabled={loading || recipeAction}>{loading ? <><span className="spinner" aria-hidden="true" /> Готовим идею…</> : <>Подобрать рецепт <span aria-hidden="true">→</span></>}</button>
          </form>
          <div className="edition-request-notes">
            <p className="account-hint">Ввод и результат проверки сохраняются в закрытом журнале диагностики до 7 дней. Не указывайте пароли и коды доступа.</p>
            <p className="account-hint">{token ? profileData.save_history ? "Новые рецепты сохраняются в вашей истории." : "История отключена: результат можно сохранить вручную." : <>Можно попробовать без входа. <button type="button" onClick={() => setAccountOpen(true)}>Войдите</button>, чтобы сохранять историю и отзывы.</>}</p>
          </div>
        </section>
        {showRecent && <aside className="history-section edition-recent" aria-labelledby="recent-recipes-title">
          <div className="history-heading">
            <div><p className="section-overline">ВАШИ ИДЕИ</p><h2 id="recent-recipes-title">Недавние рецепты</h2></div>
            <Link className="text-button" href="/history" onNavigate={cancelRecipeOpen}>Вся история →</Link>
          </div>
          {historyError && <div className="error-box" role="alert">{historyError}<button type="button" className="text-button" onClick={() => setAccountRefresh((value) => value + 1)}>Повторить загрузку</button></div>}
          {historyLoading ? <p role="status">Загружаем историю…</p> : history.length > 0 && <ul className="history-list">
            {history.slice(0, 3).map((item) => <li key={item.id}>
              <button className="history-item" disabled={loading} type="button" onClick={() => openHistory(item)}>
                <span className="history-bullet" aria-hidden="true"><WorkspaceIcon name="cook" /></span>
                <span><strong>{item.title}</strong><small>{item.mode === "from_products" ? "Из продуктов дома" : "По пожеланиям"}</small></span>
                <span className="history-arrow" aria-hidden="true">↗</span>
              </button>
            </li>)}
          </ul>}
        </aside>}
      </div> : <div className="content-grid journal-grid edition-single show-recipe" id="top">
        {recipe && recipeMatchesRoute ? <section className="result-panel" aria-labelledby="recipe-title">
          <article className="recipe-result" id="recipe-result">
            <RecipePresented receipt={recipe.presentation_receipt} token={token || undefined} elementId="recipe-result" />
            {returnToLibrary && <button className="text-button recipe-library-back" type="button" onClick={() => router.push(returnToLibrary)}>{returnToLibrary === "/recommendations" ? "← К идеям из книги" : "← К списку с фильтрами"}</button>}
            <div className="recipe-navigation"><button className="text-button" type="button" disabled={loading || recipeAction} onClick={editRequest}>← Изменить запрос</button><button className="button button-outline" type="button" onClick={() => void refineRecipe("replace")} disabled={!recipeRequest || loading || recipeAction}>{loading ? "Готовим…" : "Другой рецепт по тем же вводным"}</button></div>
            {view === "recipe" && error && !accountOpen && <div className={reportableError ? "error-box" : "request-note"} role={reportableError ? "alert" : "status"}>{error}<small>Текущий рецепт остался на экране.</small>{reportableError && <button type="button" className="button button-outline problem-report" onClick={() => setFeedbackOpen("problem")}>Сообщить о проблеме</button>}</div>}
            <div className="edition-recipe-heading">
              <div className="result-topline">
                {recipe.generator !== "ai" && <span className="result-label">ДЕМО-РЕЖИМ</span>}
                {recipe.preparation_time_minutes && <span className="time-badge">{recipe.preparation_time_minutes} мин</span>}
                {readingDifficulty != null && <span className="edition-difficulty">Сложность: {DIFFICULTY[readingDifficulty - 1]}{recipe.personal_difficulty != null ? " (ваша оценка)" : ""}</span>}
              </div>
              <h1 id="recipe-title" tabIndex={-1}>{recipe.title}</h1>
            </div>
            {token && <div className="recipe-actions">
              <button className="button button-secondary" type="button" onClick={saveRecipe} disabled={recipe.is_saved || recipeAction || loading}>{recipe.is_saved ? "В книге рецептов ✓" : visibleDeletedImport ? "Сохранить новую копию" : "Сохранить в книгу"}</button>
              {recipe.id && <>
                <button className="button button-outline recipe-share" type="button" onClick={shareRecipe} disabled={recipeAction || loading}>↗ Поделиться</button>
                {recipe.is_saved && <button className="text-button" type="button" onClick={removeFromFavorites} disabled={recipeAction || loading}>Убрать из избранного</button>}
              </>}
            </div>}
            {token && recipe.id && shareMessage && <div className="share-row"><small role="status">{shareMessage}</small>{shareLink && <a className="share-link" href={shareLink}>{shareLink}</a>}</div>}
            <div className="edition-recipe-layout">
              <div className="edition-recipe-index" role="group" aria-label="Разделы рецепта">
                {RECIPE_SECTIONS.map(([section, title]) => <button key={section} type="button" aria-pressed={recipeSection === section}
                  aria-controls={`recipe-panel-${section}`} onClick={() => selectRecipeSection(section)}>{title}</button>)}
              </div>
              <div className="edition-recipe-panels">
                <div id="recipe-panel-cooking" hidden={recipeSection !== "cooking"}>
                  {!!recipe.input_products?.length && <p className="recipe-input-summary"><strong>Распознаны продукты:</strong> {recipe.input_products.join(", ")}</p>}
                  {recipe.missing_products.length > 0 && <div className="missing-box"><strong>Можно докупить</strong><span>{recipe.missing_products.join(" · ")}</span></div>}
                  <div className="result-columns"><div className="recipe-section"><h2 id="recipe-ingredients"><span aria-hidden="true">01</span> Ингредиенты</h2><ul>{recipe.ingredients.map((item, index) => <li key={`${item.name}-${index}`}><span>{item.name}</span>{item.quantity && <small>{item.quantity}</small>}</li>)}</ul></div>
                    <div className="recipe-section steps-section"><h2 id="recipe-steps"><span aria-hidden="true">02</span> Приготовление</h2><ol>{recipe.steps.map((step, index) => <li key={`${index}-${step.instruction}`}><i aria-hidden="true">{String(index + 1).padStart(2, "0")}</i><div>{step.instruction}{step.duration_minutes && <small>{step.duration_minutes} мин</small>}</div></li>)}</ol></div></div>
                  {recipe.equipment && recipe.equipment.length > 0 && <p className="recipe-footnote">Выбранные варианты приготовления: {recipe.equipment.join(", ")}</p>}
                  <p className="recipe-footnote">{recipe.review_status === "passed" ? "Проверки структуры, состава и дополнительная ИИ-проверка выполнены." : "Проверки структуры и состава выполнены. Дополнительная ИИ-проверка не запрашивалась."}</p>
                </div>
                <div id="recipe-panel-review" hidden={recipeSection !== "review"}>
                  <RecipeDifficulty recipe={recipe} token={token} busy={loading || recipeAction} onSave={saveDifficulty} />
                  <RecipeFeedback values={{ liked, suitable, tasteScore, clarityScore, review }}
                    onChange={(changes) => {
                      if (changes.liked !== undefined) setLiked(changes.liked);
                      if (changes.suitable !== undefined) setSuitable(changes.suitable);
                      if (changes.tasteScore !== undefined) setTasteScore(changes.tasteScore);
                      if (changes.clarityScore !== undefined) setClarityScore(changes.clarityScore);
                      if (changes.review !== undefined) setReview(changes.review);
                      setRatingSaved(false);
                    }}
                    onSave={saveRating} onSignIn={() => setAccountOpen(true)}
                    authenticated={!!token} persistent={!!recipe.id}
                    busy={loading || recipeAction} saved={ratingSaved} />
                </div>

                <div id="recipe-panel-refine" hidden={recipeSection !== "refine"}>
                  <div className="refine-box" id="recipe-refinement"><div className="feedback-heading"><div><h2>Что изменить или уточнить?</h2></div></div>
                    <div className="refine-options" role="group" aria-label="Способ доработки рецепта">
                      <button aria-pressed={refinement === "adjust"} className={refinement === "adjust" ? "refine-option active" : "refine-option"} onClick={() => setRefinement("adjust")} type="button">Немного изменить</button>
                      <button aria-pressed={refinement === "clarify"} className={refinement === "clarify" ? "refine-option active" : "refine-option"} onClick={() => setRefinement("clarify")} type="button">Задать вопрос</button>
                    </div>
                    <label className="field refinement-comment"><span>{refinement === "clarify" ? "Вопрос о рецепте" : "Пожелание к рецепту"}</span>
                      <div className="refine-input">
                        <textarea id="refinement-comment" value={instruction} maxLength={1000} onChange={(event) => setInstruction(event.target.value)} placeholder={refinement === "clarify" ? "Что объяснить подробнее?" : recipe.mode === "from_products" ? "Например: сделай соус менее острым" : "Например: замени рис на булгур"} rows={4} />
                        <button className="button button-dark" onClick={() => void refineRecipe(refinement)} disabled={loading || recipeAction || !instruction.trim()} type="button">{loading ? "Отправляем…" : refinement === "clarify" ? "Отправить вопрос →" : "Отправить пожелание →"}</button>
                      </div>
                    </label>
                  </div>
                </div>
              </div>
            </div>
            <footer className="edition-recipe-footer">
              {recipe.warning && <p className="recipe-warning">{recipe.warning}</p>}
              {token && recipe.id && <button className="text-button recipe-delete" type="button" onClick={deleteRecipe} disabled={recipeAction || loading}>Удалить рецепт</button>}
            </footer>
          </article>
        </section> : loading || !authReady ? <p role="status">Открываем рецепт…</p> : !error ? <section className="edition-unavailable"><h1>Рецепт недоступен</h1><p>Подберите новый рецепт или откройте сохранённый из книги.</p><Link className="button button-primary" href="/">К подбору</Link></section> : null}
      </div>}

      </main>
      <footer>
        {view === "form" && <p className="edition-safety-footer">{EXCLUSION_NOTICE}</p>}
        <div className="footer"><Link className="brand footer-brand" href="/"><span className="brand-name">SmartBite</span></Link><Link href="/help" aria-current={view === "help" ? "page" : undefined}>Как это работает</Link><span>Рецепты требуют проверки перед приготовлением.</span></div>
      </footer>
      </div>

      {notice && <div className="toast" role="status">{notice}<button onClick={() => setNotice("")} aria-label="Закрыть уведомление">×</button></div>}
      {children}
      {accountOpen && <AccountDialog onClose={() => setAccountOpen(false)}>
          {error && <div className="error-box" role="alert">{error}<button type="button" className="text-button" onClick={() => setError("")} aria-label="Закрыть уведомление">×</button></div>}
          {token ? <>
            <p className="section-overline">ПРОФИЛЬ ПИТАНИЯ</p>
            <h2 id="account-title">{profileSetup ? "Что учитывать в ваших рецептах?" : "Ваши предпочтения"}</h2>
            <p className="modal-email">{email}</p>
            <p className="modal-copy">Эти данные сохраняются в аккаунте и учитываются при каждом подборе. Их можно изменить в любой момент.</p>
            <label className="field"><span>Продукты, которые не предлагать <em>необязательно</em></span>
              <textarea autoFocus rows={3} value={profileExclusions} onChange={(event) => setProfileExclusions(event.target.value)} placeholder="Например: молоко, арахис" />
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
      </AccountDialog>}
    </div>
  );
}
