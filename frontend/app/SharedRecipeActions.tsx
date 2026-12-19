"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import AccountAccess from "./AccountAccess";
import { api, ApiError } from "./api";

type Session = { access_token: string; email: string };
type Identity = { token: string; email: string };
type AuthState = Identity & {
  share: string; revision: number; status: "guest" | "checking" | "ready" | "error";
};
type ImportState = Identity & {
  share: string; status: "loading" | "saved" | "error" | "deleted";
  id?: number; is_saved?: boolean; message?: string;
};
type LoginStep = { share: string; version: number };
type ImportKey = { owner: string; share: string; key: string };
const CACHE_NAME = "smartbite-shared-imports-v1";
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const normalizeEmail = (value: string) => value.trim().toLowerCase();

function storedIdentity(): Identity {
  try {
    return {
      token: window.sessionStorage.getItem("smartbite-token") || "",
      email: normalizeEmail(window.sessionStorage.getItem("smartbite-email") || ""),
    };
  } catch { return { token: "", email: "" }; }
}

function sameIdentity(left: Identity, right: Identity) {
  return left.token === right.token && left.email === right.email;
}

function clearIdentity(expected: Identity) {
  if (!sameIdentity(storedIdentity(), expected)) return;
  try {
    window.sessionStorage.removeItem("smartbite-token");
    window.sessionStorage.removeItem("smartbite-email");
  } catch { /* Заблокированное хранилище не мешает чтению публичного рецепта. */ }
}

class ImportStorageError extends Error {}

function importKey(owner: string, share: string, fresh: boolean, memory: Map<string, string>) {
  const binding = JSON.stringify([owner, share]);
  try {
    const source = window.sessionStorage.getItem(CACHE_NAME);
    if (source !== null && source.length > 30_000) throw new Error();
    const parsed: unknown = source === null ? [] : JSON.parse(source);
    if (!Array.isArray(parsed)) throw new Error();
    const valid = parsed.filter((entry): entry is ImportKey =>
      entry && typeof entry.owner === "string" && entry.owner.length <= 320
      && typeof entry.share === "string" && entry.share.length <= 512
      && typeof entry.key === "string" && UUID_V4.test(entry.key));
    if (valid.length !== parsed.length) throw new Error();
    let entries = valid.map(({ owner, share, key }) => ({ owner, share, key }));
    const previous = entries.filter((entry) => entry.owner === owner && entry.share === share);
    if (previous.length > 1) throw new Error();
    const remembered = memory.get(binding);
    if (remembered && (!UUID_V4.test(remembered) || !fresh && previous[0] && previous[0].key !== remembered))
      throw new Error();
    const oldKey = remembered || previous[0]?.key;
    const key = !fresh && oldKey || crypto.randomUUID();
    if (!UUID_V4.test(key) || fresh && key === oldKey) throw new Error();
    entries = entries.filter((entry) => entry.owner !== owner || entry.share !== share);
    entries.push({ owner, share, key });
    const record = JSON.stringify(entries.slice(-12));
    window.sessionStorage.setItem(CACHE_NAME, record);
    if (window.sessionStorage.getItem(CACHE_NAME) !== record) throw new Error();
    memory.set(binding, key);
    if (memory.size > 12) memory.delete(memory.keys().next().value!);
    return key;
  } catch {
    throw new ImportStorageError("Не удалось подготовить сохранение. Разрешите хранение данных этой вкладки и повторите попытку.");
  }
}

export default function SharedRecipeActions({ shareToken }: { shareToken: string }) {
  const router = useRouter();
  const [mounted, setMounted] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [auth, setAuth] = useState<AuthState | null>(null);
  const [operation, setOperation] = useState<ImportState | null>(null);
  const [email, setEmail] = useState("");
  const [login, setLogin] = useState<LoginStep | null>(null);
  const [notice, setNotice] = useState<{ share: string; message: string } | null>(null);
  const alive = useRef(false);
  const currentShare = useRef(shareToken);
  currentShare.current = shareToken;
  const loginVersion = useRef(0);
  const currentLogin = useRef<LoginStep | null>(null);
  currentLogin.current = login;
  const request = useRef<AbortController | null>(null);
  const requestRevision = useRef(0);
  const keys = useRef(new Map<string, string>());
  const pendingSave = useRef<{ share: string; token: string } | null>(null);

  // Смена владельца скрывает результат уже в render, до очистки прежних эффектов.
  const stored = mounted ? storedIdentity() : { token: "", email: "" };
  const visibleAuth = mounted && auth?.share === shareToken && auth.revision === refresh
    && sameIdentity(auth, stored) ? auth : null;
  const ready = visibleAuth?.status === "ready" ? visibleAuth : null;
  const visibleOperation = ready && operation?.share === shareToken
    && sameIdentity(operation, ready) ? operation : null;
  const saving = visibleOperation?.status === "loading";
  const showLogin = visibleAuth?.status === "guest" && login?.share === shareToken;

  useEffect(() => {
    alive.current = true;
    setMounted(true);
    const inspect = () => setRefresh((value) => value + 1);
    window.addEventListener("focus", inspect);
    window.addEventListener("storage", inspect);
    return () => {
      alive.current = false;
      requestRevision.current += 1;
      request.current?.abort();
      request.current = null;
      currentLogin.current = null;
      window.removeEventListener("focus", inspect);
      window.removeEventListener("storage", inspect);
    };
  }, []);

  useEffect(() => {
    if (!mounted) return;
    const controller = new AbortController();
    const identity = { token: stored.token, email: stored.email };
    const scope = { ...identity, share: shareToken, revision: refresh };
    const current = () => alive.current && !controller.signal.aborted
      && currentShare.current === shareToken && sameIdentity(storedIdentity(), identity);
    setOperation((previous) => previous?.status === "loading" ? null : previous);
    if (pendingSave.current?.share !== shareToken) pendingSave.current = null;
    if (!identity.token) {
      setEmail("");
      setAuth({ ...scope, status: "guest" });
    } else {
      setAuth({ ...scope, status: "checking" });
      void api<{ email: string }>("/api/profile", { signal: controller.signal }, identity.token)
        .then((profile) => {
          if (!current()) return;
          const confirmed = typeof profile.email === "string" ? normalizeEmail(profile.email) : "";
          if (!confirmed) throw new Error("Не удалось подтвердить аккаунт.");
          if (confirmed !== identity.email) {
            window.sessionStorage.setItem("smartbite-email", confirmed);
            setAuth(null);
            setRefresh((value) => value + 1);
            return;
          }
          setAuth({ ...scope, email: confirmed, status: "ready" });
        })
        .catch((caught: unknown) => {
          if (!current()) return;
          if (caught instanceof ApiError && (caught.status === 401 || caught.code === "EMAIL_NOT_VERIFIED")) {
            clearIdentity(identity);
            pendingSave.current = null;
            setNotice({ share: shareToken, message: "Сессия истекла. Войдите снова, чтобы сохранить рецепт." });
            setRefresh((value) => value + 1);
          } else setAuth({ ...scope, status: "error" });
        });
    }
    return () => {
      controller.abort();
      requestRevision.current += 1;
      request.current?.abort();
      request.current = null;
    };
  }, [mounted, shareToken, stored.token, stored.email, refresh]);

  useEffect(() => {
    if (!ready || pendingSave.current?.share !== shareToken || pendingSave.current.token !== ready.token) return;
    pendingSave.current = null;
    void save(ready);
  }, [shareToken, ready?.token, ready?.email]);

  function openLogin() {
    const step = { share: shareToken, version: ++loginVersion.current };
    currentLogin.current = step;
    setLogin(step);
  }

  function cancelLogin() {
    currentLogin.current = null;
    loginVersion.current += 1;
    pendingSave.current = null;
    setLogin(null);
  }

  async function completeAuthentication(session: Session, step: LoginStep) {
    if (!alive.current || currentShare.current !== step.share
      || loginVersion.current !== step.version || currentLogin.current !== step || storedIdentity().token) return;
    const identity = { token: session.access_token, email: normalizeEmail(session.email) };
    if (!identity.token || !identity.email) return;
    try {
      window.sessionStorage.setItem("smartbite-token", identity.token);
      window.sessionStorage.setItem("smartbite-email", identity.email);
    } catch {
      clearIdentity(storedIdentity().token === identity.token ? storedIdentity() : identity);
      setNotice({ share: shareToken, message: "Разрешите хранение данных этой вкладки, чтобы войти и сохранить рецепт." });
      return;
    }
    pendingSave.current = { share: shareToken, token: identity.token };
    currentLogin.current = null;
    setLogin(null);
    setNotice(null);
    setEmail(identity.email);
    setRefresh((value) => value + 1);
  }

  async function save(identity: AuthState, fresh = false) {
    if (request.current || !alive.current || currentShare.current !== shareToken
      || !sameIdentity(storedIdentity(), identity)) return;
    const controller = new AbortController();
    const revision = ++requestRevision.current;
    request.current = controller;
    const scope = { token: identity.token, email: identity.email, share: shareToken };
    const current = () => alive.current && !controller.signal.aborted
      && requestRevision.current === revision && currentShare.current === shareToken
      && sameIdentity(storedIdentity(), identity);
    setOperation({ ...scope, status: "loading" });
    try {
      const key = importKey(identity.email, shareToken, fresh, keys.current);
      const result = await api<{ id: number; is_saved: boolean }>(`/api/shared/recipes/${encodeURIComponent(shareToken)}/import`, {
        method: "POST", body: "{}", headers: { "Idempotency-Key": key }, signal: controller.signal,
      }, identity.token);
      if (!current()) return;
      if (!Number.isSafeInteger(result?.id) || result.id <= 0 || typeof result.is_saved !== "boolean") throw new Error("Некорректный ответ сохранения.");
      setOperation({ ...scope, status: "saved", id: result.id, is_saved: result.is_saved });
    } catch (caught: unknown) {
      if (!current()) return;
      if (caught instanceof ApiError && caught.status === 401) {
        clearIdentity(identity);
        setEmail(identity.email);
        setNotice({ share: shareToken, message: "Сессия истекла. Войдите снова, чтобы завершить сохранение." });
        setRefresh((value) => value + 1);
        openLogin();
        return;
      }
      const deleted = caught instanceof ApiError && caught.code === "IMPORT_DELETED"
        || caught instanceof ImportStorageError && fresh;
      const message = caught instanceof ImportStorageError ? caught.message : deleted
        ? "Ваша сохранённая копия была удалена. При желании можно сохранить новую."
        : caught instanceof ApiError && caught.status === 404
          ? "Ссылка больше не действует или исходный рецепт удалён. Сохранить его сейчас нельзя."
          : caught instanceof ApiError && caught.status === 422
            ? "Состав не прошёл проверку ваших исключений. Проверьте профиль или выберите другой рецепт."
            : caught instanceof ApiError && caught.code === "IMPORT_KEY_CONFLICT"
              ? "Не удалось подтвердить сохранение. Проверьте избранное перед следующей попыткой."
              : "Не удалось подтвердить сохранение. Проверьте соединение и повторите попытку.";
      setOperation({ ...scope, status: deleted ? "deleted" : "error", message });
    } finally { if (request.current === controller) request.current = null; }
  }

  function beginSave() {
    if (saving || request.current) return;
    if (ready && sameIdentity(storedIdentity(), ready)) void save(ready, visibleOperation?.status === "deleted");
    else if (visibleAuth?.status === "guest" && !storedIdentity().token) openLogin();
    else setRefresh((value) => value + 1);
  }

  function openSaved() {
    if (!ready || !sameIdentity(storedIdentity(), ready) || visibleOperation?.status !== "saved" || !visibleOperation.id) return;
    router.push(`/recipes/${visibleOperation.id}?return_to=${encodeURIComponent(visibleOperation.is_saved ? "/favorites" : "/history")}`);
  }

  return <section className="profile-card" aria-labelledby="shared-save-title" aria-busy={saving || !visibleAuth || visibleAuth.status === "checking"}>
    <h2 id="shared-save-title">Сохраните рецепт себе</h2>
    <p>В избранном появится ваша отдельная копия. Наличие продуктов, личные условия и оценки автора не переносятся. После приготовления можно поставить свои оценки вкуса и понятности.</p>
    {visibleOperation?.status === "saved" ? <>
      <p className="profile-success" role="status">{visibleOperation.is_saved ? "Рецепт сохранён в ваше избранное." : "Ваша копия уже есть в истории, но сейчас не в избранном. Откройте её, чтобы сохранить снова."}</p>
      <button className="button button-primary" type="button" onClick={openSaved}>Открыть и оценить</button>
    </> : <>
      {visibleOperation?.message && <p className="error-box" role="alert">{visibleOperation.message}</p>}
      {visibleAuth?.status === "error" ? <>
        <p className="error-box" role="alert">Не удалось проверить вход. Рецепт и ссылка остались на странице.</p>
        <button className="button button-outline" type="button" onClick={() => setRefresh((value) => value + 1)}>Повторить проверку входа</button>
      </> : <button className="button button-primary" type="button" onClick={beginSave}
        disabled={!visibleAuth || visibleAuth.status === "checking" || saving || Boolean(showLogin)}>
        {saving ? "Сохраняем…" : !visibleAuth || visibleAuth.status === "checking" ? "Проверяем вход…"
          : visibleOperation?.status === "deleted" ? "Сохранить новую копию" : "Сохранить в избранное"}
      </button>}
      {visibleAuth?.status === "guest" && notice?.share === shareToken && <p className="auth-message" role="status">{notice.message}</p>}
      {showLogin && login && <div role="region" aria-labelledby="account-title">
        <p>Войдите или зарегистрируйтесь здесь. После входа сохраним этот рецепт, ссылка останется открытой.</p>
        <AccountAccess key={`${login.share}:${login.version}`} email={email} onEmailChange={setEmail}
          onAuthenticated={(session) => completeAuthentication(session, login)} />
        <button className="text-button modal-skip" type="button" onClick={cancelLogin}>Отмена</button>
      </div>}
    </>}
    {ready && <p><a className="text-button" href="/favorites">Моё избранное</a> · <a className="text-button" href="/profile">Проверить мои исключения</a></p>}
  </section>;
}
