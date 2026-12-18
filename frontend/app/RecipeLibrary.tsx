"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { api } from "./api";
import { HistoryItem } from "./recipe-library";

type RecipePage = { items: HistoryItem[]; total: number; pages: number; page: number; page_size: number };

export default function RecipeLibrary({ token, kind, onOpen, onNew }: {
  token: string; kind: "saved" | "history"; onOpen: (item: HistoryItem) => void; onNew: () => void;
}) {
  const router = useRouter();
  const params = useSearchParams();
  const rawPage = Number(params.get("page") || 1);
  const page = Number.isSafeInteger(rawPage) && rawPage > 0 ? rawPage : 1;
  const q = params.get("q") || "";
  const [query, setQuery] = useState(q);
  const [data, setData] = useState<RecipePage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const path = kind === "saved" ? "/favorites" : "/history";
  function url(nextPage: number, search: string) {
    const values = new URLSearchParams();
    if (nextPage > 1) values.set("page", String(nextPage));
    if (search.trim()) values.set("q", search.trim());
    return path + (values.size ? `?${values}` : "");
  }
  useEffect(() => setQuery(q), [q, kind]);
  useEffect(() => {
    if (query.trim() === q) return;
    const timer = setTimeout(() => router.replace(url(1, query), { scroll: false }), 300);
    return () => clearTimeout(timer);
  }, [query, q, kind]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError("");
    api<RecipePage>(`/api/recipes/page?${new URLSearchParams({ kind, page: String(page), page_size: "12", q })}`, { signal: controller.signal }, token)
      .then(setData).catch((caught) => { if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "Не удалось загрузить рецепты."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [token, kind, page, q, retry]);
  return <section className="library-panel" aria-labelledby="library-title">
    <div className="library-heading"><div><p className="section-overline">ВАШИ РЕЦЕПТЫ</p><h1 id="library-title">{kind === "saved" ? "Избранное" : "История генераций"}</h1><p>{data ? `${data.total} рецептов` : "Личная коллекция"}</p></div><button className="button button-primary" type="button" onClick={onNew}>Новый рецепт ↗</button></div>
    <div className="library-tools"><nav className="library-tabs" aria-label="Разделы рецептов"><Link href="/favorites" aria-current={kind === "saved" ? "page" : undefined}>Избранное</Link><Link href="/history" aria-current={kind === "history" ? "page" : undefined}>Вся история</Link></nav>
      <label className="library-search"><span>Найти рецепт</span><input type="search" value={query} maxLength={100} onChange={(event) => setQuery(event.target.value)} placeholder="Название или ингредиент" /></label></div>
    {error && <div className="error-box" role="alert">{error}<button className="text-button" type="button" onClick={() => setRetry(retry + 1)}>Повторить загрузку</button></div>}
    {loading ? <p role="status">Загружаем рецепты…</p> : !error && data?.items.length ? <>
      <div className="library-grid">{data.items.map((item) => <button className="library-card" type="button" key={item.id} onClick={() => onOpen(item)}><span className="library-card-top">{item.mode === "from_products" ? "Из того, что есть" : "По настроению"}<span aria-hidden="true">↗</span></span><h2>{item.title}</h2><p>{item.ingredients.map((ingredient) => ingredient.name).join(" · ")}</p><span className="library-card-bottom">{item.preparation_time_minutes ? `Около ${item.preparation_time_minutes} мин` : "Пошаговый рецепт"}{item.is_saved && <span>В избранном ✓</span>}</span></button>)}</div>
      <nav className="pagination" aria-label="Страницы рецептов"><button className="button button-outline" disabled={page <= 1} onClick={() => router.push(url(page - 1, q))}>← Назад</button><span>Страница {page} из {data.pages}</span><button className="button button-outline" disabled={page >= data.pages} onClick={() => router.push(url(page + 1, q))}>Далее →</button></nav>
    </> : !error && <div className="library-empty"><h2>{q ? "Ничего не нашлось" : kind === "saved" ? "Здесь будут любимые рецепты" : "Начнём с первого рецепта"}</h2><p>{q ? "Попробуйте другое название или ингредиент." : kind === "saved" ? 'Откройте рецепт и нажмите "Сохранить в книгу".' : "Если история включена в профиле, новые рецепты появятся здесь автоматически."}</p><button className="button button-outline" type="button" onClick={onNew}>Подобрать рецепт</button>{page > 1 && <Link href={path}>Первая страница</Link>}</div>}
  </section>;
}
