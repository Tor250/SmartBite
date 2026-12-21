"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";

type Mode = "login" | "register" | "verify" | "forgot" | "reset" | "code-request" | "code-login";
type EntryMode = "login" | "register" | "forgot" | "code-request";
type Session = { access_token: string; email: string };
type Challenge = { email: string; password?: string; back: EntryMode };
type Props = {
  email: string;
  onEmailChange: (email: string) => void;
  onAuthenticated: (session: Session) => Promise<void>;
  initialVerification?: boolean;
};

const titles: Record<Mode, string> = {
  login: "С возвращением", register: "Создать аккаунт", verify: "Подтвердите почту",
  forgot: "Восстановить пароль", reset: "Новый пароль",
  "code-request": "Войти по коду", "code-login": "Код входа",
};

export default function AccountAccess({ email, onEmailChange, onAuthenticated, initialVerification }: Props) {
  // После повторного открытия нет пароля в памяти: сначала обычный вход.
  const [mode, setMode] = useState<Mode>("login");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [challenge, setChallenge] = useState<Challenge | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState(initialVerification
    ? "Введите адрес и пароль для входа. Если почта ещё не подтверждена, продолжим с кодом." : "");
  const [cooldown, setCooldown] = useState(0);
  const [focusVersion, setFocusVersion] = useState(0);
  const revision = useRef(0);
  const expectedEmail = useRef(email);
  const emailField = useRef<HTMLInputElement | null>(null);
  const codeField = useRef<HTMLInputElement | null>(null);
  const focusedMode = useRef<Mode | null>(null);
  const focusedVersion = useRef(-1);

  useEffect(() => {
    if (loading) return;
    if (focusedMode.current === mode && focusedVersion.current === focusVersion) return;
    focusedMode.current = mode;
    focusedVersion.current = focusVersion;
    const codeStep = mode === "verify" || mode === "reset" || mode === "code-login";
    (codeStep ? codeField.current : emailField.current)?.focus();
  }, [mode, loading, focusVersion]);

  useEffect(() => () => { revision.current += 1; }, []);
  useEffect(() => {
    if (expectedEmail.current === email) return;
    expectedEmail.current = email;
    switchMode(challenge?.back ?? "login");
    setNotice("Адрес изменён. Начните этот шаг заново, чтобы получить код для нового адреса.");
  }, [email]);
  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = window.setTimeout(() => setCooldown((value) => Math.max(0, value - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [cooldown]);

  function switchMode(next: Mode) {
    revision.current += 1;
    setMode(next); setError(""); setNotice("");
    setPassword(""); setCode(""); setChallenge(null);
    setCooldown(0); setLoading(false);
  }

  function changeEmail(value: string) {
    expectedEmail.current = value;
    switchMode(mode);
    onEmailChange(value);
  }

  async function sendCode() {
    if (loading || cooldown > 0) return;
    if (!challenge || (mode === "verify" && !challenge.password)) {
      switchMode("login");
      setNotice("Сначала введите адрес и пароль для входа.");
      return;
    }
    const current = ++revision.current;
    setLoading(true); setError("");
    try {
      const path = mode === "code-login" ? "/api/auth/login/code/request"
        : mode === "reset" ? "/api/auth/password/request" : "/api/auth/email/request";
      const result = await api<{ message: string }>(path, {
        method: "POST", body: JSON.stringify({ email: challenge.email }),
      });
      if (revision.current !== current) return;
      setFocusVersion((value) => value + 1);
      setCode(""); setNotice(result.message); setCooldown(60);
    } catch (caught) {
      if (revision.current !== current) return;
      if (caught instanceof ApiError && caught.status === 429) setCooldown(60);
      setError(caught instanceof Error ? caught.message : "Не удалось запросить код.");
    } finally { if (revision.current === current) setLoading(false); }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (loading) return;
    const isRequest = mode === "register" || mode === "forgot" || mode === "code-request";
    if (isRequest && cooldown > 0) return;
    const codeStep = mode === "verify" || mode === "reset" || mode === "code-login";
    if (codeStep && (!challenge || (mode === "verify" && !challenge.password))) {
      switchMode("login"); setNotice("Начните вход заново. Данные подтверждения не сохраняются после закрытия.");
      return;
    }
    if (codeStep && !/^[0-9]{6}$/.test(code)) {
      setError("Введите шестизначный код из письма."); codeField.current?.focus(); return;
    }
    const current = ++revision.current;
    const address = challenge?.email ?? email.trim();
    const enteredPassword = password;
    setLoading(true); setError(""); setNotice("");
    try {
      if (mode === "register") {
        const result = await api<{ email: string; message: string }>("/api/auth/register", {
          method: "POST", body: JSON.stringify({ email: address, password: enteredPassword }),
        });
        if (revision.current !== current) return;
        expectedEmail.current = result.email;
        onEmailChange(result.email);
        setChallenge({ email: result.email, password: enteredPassword, back: "register" });
        setPassword(""); setCode(""); setMode("verify"); setNotice(result.message); setCooldown(60);
      } else if (mode === "login" || mode === "verify" || mode === "code-login") {
        const body = mode === "login" ? { email: address, password: enteredPassword }
          : mode === "code-login" ? { email: address, code }
            : { email: address, code, password: challenge!.password };
        const path = mode === "login" ? "/api/auth/login"
          : mode === "code-login" ? "/api/auth/login/code/verify" : "/api/auth/email/verify";
        const session = await api<Session>(path, { method: "POST", body: JSON.stringify(body) });
        if (revision.current !== current) return;
        setPassword(""); setCode(""); setChallenge(null); setMode("login");
        await onAuthenticated(session);
      } else if (mode === "forgot" || mode === "code-request") {
        const result = await api<{ message: string }>(mode === "code-request"
          ? "/api/auth/login/code/request" : "/api/auth/password/request", {
          method: "POST", body: JSON.stringify({ email: address }),
        });
        if (revision.current !== current) return;
        setChallenge({ email: address, back: mode });
        setPassword(""); setCode(""); setMode(mode === "code-request" ? "code-login" : "reset");
        setNotice(result.message); setCooldown(60);
      } else {
        const result = await api<{ message: string }>("/api/auth/password/reset", {
          method: "POST", body: JSON.stringify({ email: address, code, password: enteredPassword }),
        });
        if (revision.current !== current) return;
        switchMode("login"); setNotice(result.message);
      }
    } catch (caught) {
      if (revision.current !== current) return;
      if (caught instanceof ApiError && caught.code === "EMAIL_NOT_VERIFIED" && mode === "login") {
        setChallenge({ email: address, password: enteredPassword, back: "login" });
        setPassword(""); setCode(""); setMode("verify");
        setNotice("Нужно подтвердить адрес. Запросите код кнопкой ниже.");
      } else {
        if (caught instanceof ApiError && caught.status === 429) setCooldown(60);
        setError(caught instanceof Error ? caught.message : "Не удалось выполнить запрос.");
      }
    } finally { if (revision.current === current) setLoading(false); }
  }

  const codeStep = mode === "verify" || mode === "reset" || mode === "code-login";
  const requestStep = mode === "register" || mode === "forgot" || mode === "code-request";
  return <>
    <p className="section-overline">ВАШИ РЕЦЕПТЫ</p>
    <h2 id="account-title">{titles[mode]}</h2>
    <p className="modal-copy" id="account-step-note">{codeStep
      ? "Введите шестизначный код из письма. Он действует 10 минут. Если письма нет, проверьте папку со спамом."
      : "Сохраняйте рецепты и возвращайтесь к ним в своей книге."}</p>
    <div className="auth-switch">
      <button type="button" className={mode === "login" ? "active" : ""} onClick={() => switchMode("login")} disabled={loading}>Войти</button>
      <button type="button" className={mode === "register" ? "active" : ""} onClick={() => switchMode("register")} disabled={loading}>Регистрация</button>
    </div>
    <form onSubmit={submit} aria-busy={loading}>
      {codeStep
        ? <p className="auth-message" id="account-code-address">Адрес для кода: <strong>{challenge?.email}</strong></p>
        : <label className="field"><span>Электронная почта</span><input ref={emailField} autoFocus type="email" autoComplete="email" value={email} onChange={(event) => changeEmail(event.target.value)} disabled={loading} required /></label>}
      {codeStep && <label className="field"><span>Код из письма</span><input ref={codeField} autoFocus inputMode="numeric" autoComplete="one-time-code" aria-describedby="account-step-note account-code-address" pattern="[0-9]{6}" minLength={6} maxLength={6} value={code} onChange={(event) => setCode(event.target.value)} disabled={loading} required /></label>}
      {(mode === "login" || mode === "register" || mode === "reset") && <label className="field"><span>{mode === "reset" ? "Новый пароль" : "Пароль"}</span><input type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} aria-describedby={mode === "register" || mode === "reset" ? "account-password-hint" : undefined} minLength={mode === "login" ? 1 : 10} maxLength={128} value={password} onChange={(event) => setPassword(event.target.value)} disabled={loading} required /></label>}
      {(mode === "register" || mode === "reset") && <p id="account-password-hint" className="password-hint">От 10 до 128 символов: буквы с цифрами или символами. Можно фразу из четырёх слов длиной от 20 символов. Без простых повторов.</p>}
      {error && <p className="auth-message auth-message-error" role="alert">{error}</p>}
      {notice && <p className="auth-message" role="status">{notice}</p>}
      <button className="button button-primary modal-submit" type="submit" disabled={loading || (requestStep && cooldown > 0)}>{loading ? "Подождите…" : requestStep && cooldown > 0 ? `Повторная попытка через ${cooldown} с` : mode === "verify" ? "Подтвердить и войти" : mode === "forgot" || mode === "code-request" ? "Получить код" : mode === "reset" ? "Сохранить новый пароль" : mode === "register" ? "Зарегистрироваться" : "Войти"}</button>
    </form>
    {codeStep && <button className="text-button modal-skip" type="button" onClick={() => switchMode(challenge?.back ?? "login")} disabled={loading}>Назад</button>}
    {mode === "login" && <button className="text-button modal-skip" type="button" onClick={() => switchMode("code-request")} disabled={loading}>Войти по коду из письма</button>}
    {mode === "login" && <button className="text-button modal-skip" type="button" onClick={() => switchMode("forgot")} disabled={loading}>Забыли пароль?</button>}
    {codeStep && <button className="text-button modal-skip" type="button" onClick={sendCode} disabled={loading || cooldown > 0}>{cooldown > 0 ? `Повторная отправка через ${cooldown} с` : "Отправить код ещё раз"}</button>}
  </>;
}
