"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "./api";

type Mode = "login" | "register" | "verify" | "forgot" | "reset" | "code-request" | "code-login";
type Session = { access_token: string; email: string };
type Props = {
  email: string;
  onEmailChange: (email: string) => void;
  onAuthenticated: (session: Session) => Promise<void>;
  initialVerification?: boolean;
};

const titles: Record<Mode, string> = {
  login: "С возвращением",
  register: "Создать аккаунт",
  verify: "Подтвердите почту",
  forgot: "Восстановить пароль",
  reset: "Новый пароль",
  "code-request": "Войти по коду",
  "code-login": "Код входа",
};

export default function AccountAccess({ email, onEmailChange, onAuthenticated, initialVerification }: Props) {
  const [mode, setMode] = useState<Mode>(initialVerification ? "verify" : "login");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [cooldown, setCooldown] = useState(0);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = window.setTimeout(() => setCooldown((value) => Math.max(0, value - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [cooldown]);

  function switchMode(next: Mode) {
    setMode(next);
    setError("");
    setNotice("");
    setPassword("");
    setCode("");
  }

  async function sendCode() {
    setLoading(true);
    setError("");
    try {
      const path = mode === "code-login" ? "/api/auth/login/code/request" : mode === "reset" ? "/api/auth/password/request" : "/api/auth/email/request";
      const result = await api<{ message: string }>(path, { method: "POST", body: JSON.stringify({ email }) });
      setNotice(result.message);
      setCooldown(60);
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 429) setCooldown(60);
      setError(caught instanceof Error ? caught.message : "Не удалось запросить код.");
    } finally { setLoading(false); }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setNotice("");
    try {
      if (mode === "register") {
        const result = await api<{ email: string; message: string }>("/api/auth/register", {
          method: "POST", body: JSON.stringify({ email, password }),
        });
        onEmailChange(result.email);
        setMode("verify");
        setNotice(result.message);
        setCooldown(60);
      } else if (mode === "login" || mode === "verify" || mode === "code-login") {
        const session = await api<Session>(mode === "login" ? "/api/auth/login" : mode === "code-login" ? "/api/auth/login/code/verify" : "/api/auth/email/verify", {
          method: "POST", body: JSON.stringify(mode === "login" ? { email, password } : mode === "code-login" ? { email, code } : { email, code, password }),
        });
        setPassword("");
        setCode("");
        await onAuthenticated(session);
      } else if (mode === "forgot" || mode === "code-request") {
        const result = await api<{ message: string }>(mode === "code-request" ? "/api/auth/login/code/request" : "/api/auth/password/request", {
          method: "POST", body: JSON.stringify({ email }),
        });
        setMode(mode === "code-request" ? "code-login" : "reset");
        setNotice(result.message);
        setCooldown(60);
      } else {
        const result = await api<{ message: string }>("/api/auth/password/reset", {
          method: "POST", body: JSON.stringify({ email, code, password }),
        });
        switchMode("login");
        setNotice(result.message);
      }
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "EMAIL_NOT_VERIFIED") {
        setMode("verify");
        setNotice("Нужно подтвердить адрес. Запросите код кнопкой ниже.");
      } else {
        if (caught instanceof ApiError && caught.status === 429) setCooldown(60);
        setError(caught instanceof Error ? caught.message : "Не удалось выполнить запрос.");
      }
    } finally { setLoading(false); }
  }

  return <>
    <p className="section-overline">ВАШИ РЕЦЕПТЫ</p>
    <h2 id="account-title">{titles[mode]}</h2>
    <p className="modal-copy">{mode === "verify" || mode === "reset" || mode === "code-login"
      ? "Введите шестизначный код из письма. Он действует 10 минут. Если письма нет, проверьте папку со спамом."
      : "Сохраняйте рецепты и возвращайтесь к ним в своей книге."}</p>
    <div className="auth-switch">
      <button type="button" className={mode === "login" ? "active" : ""} onClick={() => switchMode("login")} disabled={loading}>Войти</button>
      <button type="button" className={mode === "register" ? "active" : ""} onClick={() => switchMode("register")} disabled={loading}>Регистрация</button>
    </div>
    <form onSubmit={submit}>
      <label className="field"><span>Электронная почта</span><input type="email" autoComplete="email" value={email} onChange={(event) => onEmailChange(event.target.value)} required /></label>
      {(mode === "verify" || mode === "reset" || mode === "code-login") && <label className="field"><span>Код из письма</span><input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" minLength={6} maxLength={6} value={code} onChange={(event) => setCode(event.target.value)} required /></label>}
      {(mode === "login" || mode === "register" || mode === "reset" || mode === "verify") && <label className="field"><span>{mode === "reset" ? "Новый пароль" : "Пароль"}</span><input type="password" autoComplete={mode === "login" || mode === "verify" ? "current-password" : "new-password"} minLength={mode === "login" || mode === "verify" ? 1 : 10} maxLength={128} value={password} onChange={(event) => setPassword(event.target.value)} required /></label>}
      {(mode === "register" || mode === "reset") && <p className="password-hint">От 10 до 128 символов: буквы с цифрами или символами. Можно фразу из четырёх слов длиной от 20 символов. Без простых повторов.</p>}
      {error && <p className="auth-message auth-message-error" role="alert">{error}</p>}
      {notice && <p className="auth-message" role="status">{notice}</p>}
      <button className="button button-primary modal-submit" type="submit" disabled={loading}>{loading ? "Подождите…" : mode === "verify" ? "Подтвердить и войти" : mode === "forgot" || mode === "code-request" ? "Получить код" : mode === "reset" ? "Сохранить новый пароль" : mode === "register" ? "Зарегистрироваться" : "Войти"}</button>
    </form>
    {mode === "login" && <button className="text-button modal-skip" type="button" onClick={() => switchMode("code-request")} disabled={loading}>Войти по коду из письма</button>}
    {mode === "login" && <button className="text-button modal-skip" type="button" onClick={() => switchMode("forgot")} disabled={loading}>Забыли пароль?</button>}
    {(mode === "verify" || mode === "reset" || mode === "code-login") && <button className="text-button modal-skip" type="button" onClick={sendCode} disabled={loading || cooldown > 0}>{cooldown > 0 ? `Повторная отправка через ${cooldown} с` : "Отправить код ещё раз"}</button>}
  </>;
}
