"use client";

import { FormEvent, useEffect, useState } from "react";

export type ProviderName = "default" | "gemini" | "qwen";
export type ProviderOption = { id: ProviderName; name: string; available: boolean };

export type ProfileData = {
  provider: ProviderName;
  email: string; preferences: string[]; exclusions: string[]; allergies: string[];
  conditions: string[]; medications: string[]; use_preferences: boolean;
  learn_from_feedback: boolean; save_history: boolean;
  ai_review_enabled: boolean; share_health_context: boolean;
};
export type ProfileEditorDraft = { draft: ProfileData; texts: Record<string, string> };

export const EMPTY_PROFILE: ProfileData = {
  provider: "default", email: "", preferences: [], exclusions: [], allergies: [], conditions: [], medications: [],
  use_preferences: true, learn_from_feedback: true, save_history: true,
  ai_review_enabled: false, share_health_context: false,
};
const lists = [
  ["preferences", "Вкусы и интересы", "Любимые кухни, блюда, вкус: итальянская кухня, неострое, больше овощей"],
  ["conditions", "Заболевания — запись в профиле", "Необязательно. Название диагноза не создаёт правил питания; конкретные продукты укажите в исключениях"],
  ["medications", "Препараты — запись в профиле", "Необязательно. Проверка взаимодействий не выполняется; название лекарства не задаёт список запретов"],
] as const;
const flags = [
  ["use_preferences", "Учитывать мои вкусы", "Использовать сохранённые интересы в новых запросах."],
  ["learn_from_feedback", "Использовать мои оценки для рекомендаций", "Передавать краткую сводку понравившихся и неподходящих рецептов."],
  ["save_history", "Сохранять историю генераций", "Если отключить, новые результаты остаются в текущей вкладке. В избранное можно сохранить вручную; старые записи не удаляются."],
  ["ai_review_enabled", "Дополнительная ИИ-проверка", "Отдельный запрос проверяет рецепт перед показом. Это дольше и расходует дополнительный запрос модели. Ошибка проверки блокирует результат."],
  ["share_health_context", "Передавать сведения о здоровье для ИИ-проверки", "Заболевания и препараты отправляются внешней модели только с этой настройкой и только при дополнительной проверке. Проверка не подтверждает медицинскую безопасность."],
] as const;

function restrictionKey(value: string) {
  return value.trim().normalize("NFKC").toLowerCase().replace(/ё/g, "е").replace(/\s+/g, " ");
}

export function profileRestrictionsText(profile: Pick<ProfileData, "allergies" | "exclusions">): string {
  const values = new Map<string, string>();
  for (const value of [...profile.allergies, ...profile.exclusions]) {
    const key = restrictionKey(value);
    if (key && !values.has(key)) values.set(key, value);
  }
  return [...values.values()].join("\n");
}

function profileTexts(profile: ProfileData): Record<string, string> {
  return { ...Object.fromEntries(lists.map(([name]) => [name, profile[name].join(", ")])), food_restrictions: profileRestrictionsText(profile) };
}

/** Устаревший флаг не отправляется даже из ранее загруженного объекта профиля. */
export function profileUpdatePayload(draft: ProfileData, texts: Record<string, string>, healthContextAvailable = true): ProfileData {
  const value = { ...draft };
  Reflect.deleteProperty(value, "collect_statistics");
  for (const [name] of lists) {
    if (!healthContextAvailable && (name === "conditions" || name === "medications")) continue;
    value[name] = (texts[name] || "").split(/[\n,;]/).map((item) => item.trim()).filter(Boolean);
  }
  // В профиле один список; сохранённое происхождение пункта не меняем.
  const restrictions = texts.food_restrictions;
  if (typeof restrictions === "string" && restrictions !== profileRestrictionsText(draft)) {
    const known = new Set([...draft.allergies, ...draft.exclusions].map(restrictionKey));
    const requested = new Map<string, string>();
    for (const line of restrictions.split("\n")) {
      const entries = known.has(restrictionKey(line)) ? [line] : line.split(/[,;]/);
      for (const entry of entries) {
        const key = restrictionKey(entry);
        if (key && !requested.has(key)) requested.set(key, entry.trim());
      }
    }
    value.allergies = draft.allergies.filter((entry) => requested.has(restrictionKey(entry)));
    value.exclusions = [...draft.exclusions.filter((entry) => requested.has(restrictionKey(entry))),
      ...[...requested].filter(([key]) => !known.has(key)).map(([, entry]) => entry)];
  }
  return value;
}

export default function ProfilePage({ profile, providers, healthContextAvailable, onSave, onDelete, onLogout, loading, onViewFeedback,
  recoveredDraft, onDraftChange }: {
  providers: ProviderOption[]; healthContextAvailable: boolean;
  onDelete: () => Promise<void>;
  profile: ProfileData; onSave: (value: ProfileData) => Promise<void>; onLogout: () => void; loading: boolean;
  onViewFeedback?: () => void;
  recoveredDraft?: ProfileEditorDraft | null;
  onDraftChange?: (draft: ProfileEditorDraft | null) => void;
}) {
  const [draft, setDraft] = useState(profile);
  const [texts, setTexts] = useState(() => profileTexts(profile));
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    setDraft(recoveredDraft?.draft ?? profile);
    setTexts(recoveredDraft?.texts ?? profileTexts(profile));
    onDraftChange?.(recoveredDraft ?? null);
    // Смена функции уведомления не должна сбрасывать ввод.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile, recoveredDraft]);
  function changeTexts(value: Record<string, string>) {
    setTexts(value); setSaved(false); onDraftChange?.({ draft, texts: value });
  }
  function changeDraft(value: ProfileData) {
    setDraft(value); setSaved(false); onDraftChange?.({ draft: value, texts });
  }
  async function submit(event: FormEvent) {
    event.preventDefault(); setError(""); setSaved(false);
    const value = profileUpdatePayload(draft, texts, healthContextAvailable);
    try { await onSave(value); setSaved(true); }
    catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось сохранить профиль."); }
  }
  return <section className="profile-page" aria-labelledby="profile-page-title">
    <div className="library-heading"><div><p className="section-overline">ЛИЧНОЕ ПРОСТРАНСТВО</p><h1 id="profile-page-title">Мой профиль</h1><p>{profile.email}</p></div><button type="button" className="button button-outline" onClick={onLogout} disabled={loading}>Выйти</button></div>
    <form onSubmit={submit}>
      {recoveredDraft && <p role="status">Восстановлен черновик профиля. Проверьте поля и сохраните его отдельно; профиль в аккаунте пока не изменён.</p>}
      <div className="profile-columns"><section className="profile-card"><h2>Питание и интересы</h2><p>Вкусы и явные пищевые исключения для подбора. Короткие фразы разделяйте запятыми или новой строкой.</p><p role="note">Подбор лечебного питания по диагнозу и проверка сочетаний еды с лекарствами пока не поддерживаются. Конкретные ограничения по рекомендации врача или инструкции к препарату укажите в поле «Пищевые исключения».</p>{!healthContextAvailable && <p role="note">Для подбора учитываются конкретные пищевые исключения, а не названия диагнозов или лекарств.</p>}<p><small>Не указывайте диагнозы и препараты в свободных пожеланиях и вкусах: этот текст отправляется генератору как кулинарный запрос.</small></p>
        <div className="field">
          <label htmlFor="profile-food-restrictions">Пищевые исключения</label>
          <textarea id="profile-food-restrictions" aria-describedby="profile-food-restrictions-hint" rows={4} maxLength={6500}
            value={texts.food_restrictions ?? ""} onChange={(event) => {
              changeTexts({ ...texts, food_restrictions: event.target.value });
            }} />
          <small id="profile-food-restrictions-hint">Укажите продукты, которые вы не едите, в том числе из-за аллергии. Разделяйте названия запятыми или переносами строк. «Орехи» исключат и арахис. Можно указать только нужные виды, например «миндаль и кешью».</small>
        </div>
        {lists.filter(([name]) => healthContextAvailable || (name !== "conditions" && name !== "medications")).map(([name, title, hint]) => <div className="field" key={name}><label htmlFor={`profile-${name}`}>{title}</label><textarea id={`profile-${name}`} aria-describedby={`profile-${name}-hint`} rows={3} value={texts[name] ?? ""} maxLength={3000} onChange={(event) => changeTexts({ ...texts, [name]: event.target.value })} /><small id={`profile-${name}-hint`}>{hint}</small></div>)}
        <p><a href="/help#food-exclusions" target="_blank" rel="noopener noreferrer">Какие пищевые исключения поддерживаются? (новая вкладка)</a></p>
      </section><section className="profile-card"><h2>Персонализация и данные</h2><p>Пищевые исключения проверяются всегда. Учёт вкусов, оценок и хранение истории настраиваются отдельно.</p><p>Общие отчёты содержат технические счётчики и числа действий, без адресов почты, текстов запросов и отзывов. Доступ к отчётам закрыт.</p>
        <div className="field"><label htmlFor="profile-provider">Предпочтительный генератор</label><select id="profile-provider" value={draft.provider} onChange={(event) => changeDraft({ ...draft, provider: event.target.value as ProviderName })}>{providers.map((value) => <option key={value.id} value={value.id} disabled={!value.available}>{value.name}{value.available ? "" : " — не подключён"}</option>)}</select></div>
        {flags.filter(([name]) => name !== "share_health_context" || healthContextAvailable).map(([name, title, hint]) => <label className="profile-toggle" key={name}><input type="checkbox" checked={draft[name]} disabled={name === "share_health_context" && !healthContextAvailable} onChange={(event) => changeDraft({ ...draft, [name]: event.target.checked })} /><span><strong>{title}</strong><small>{name === "share_health_context" && !healthContextAvailable ? "На этом сервере отправка заболеваний и препаратов внешней модели отключена." : hint}</small></span></label>)}
      </section></div>
      {error && <p className="error-box" role="alert">{error}</p>}
      {saved && <p className="profile-success" role="status">Профиль сохранён</p>}
      <button className="button button-primary" type="submit" disabled={loading}>{loading ? "Сохраняем…" : "Сохранить профиль"}</button>
    </form>
    {onViewFeedback && <section className="profile-card"><h2>Обратная связь с сервисом</h2>
      <p>Посмотрите свои сообщения и их статус обработки.</p>
      <button className="button button-outline" type="button" disabled={loading} onClick={onViewFeedback}>Мои обращения</button>
    </section>}
    <div className="profile-delete"><h2>Удаление аккаунта</h2><p>Удалятся профиль, история, избранное, отзывы и связанные технические события. Публичные ссылки перестанут работать.</p><button className="text-button recipe-delete" type="button" disabled={loading} onClick={() => { setError(""); void onDelete().catch((caught) => setError(caught instanceof Error ? caught.message : "Не удалось удалить аккаунт.")); }}>Удалить аккаунт и данные</button></div>
  </section>;
}
