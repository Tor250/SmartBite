import {
  NUTRITION_ARTICLES, READING_SOURCES, READING_DISCLAIMER,
  publishedNutritionArticles, materialDateLabel,
} from "./nutrition-reading";

export default function NutritionReading({
  articles = NUTRITION_ARTICLES, sources = READING_SOURCES,
}: { articles?: readonly unknown[]; sources?: readonly unknown[] }) {
  const published = publishedNutritionArticles(articles, sources);
  if (!published.length) return null;
  return <section id="nutrition-reading" aria-labelledby="nutrition-reading-title">
    <h2 id="nutrition-reading-title">Справочные материалы о питании</h2>
    <p>Общие сведения о рационе и расчёте пищевой ценности. Они не меняют ваши исключения или условия рецепта.</p>
    <div className="profile-columns">
      {published.map((article) => <article className="profile-card" id={article.id} key={article.id} aria-labelledby={article.id + "-title"}>
        <p className="section-overline">{article.audience}</p>
        <h3 id={article.id + "-title"}>{article.title}</h3>
        {article.paragraphs.map((paragraph, index) => <p key={index}>{paragraph}</p>)}
        <p>Источник: <a href={article.source.url} target="_blank" rel="noopener noreferrer">{article.source.publisher}: {article.source.title}</a></p>
        <p>{article.source.publishedOn && <>Материал от <time dateTime={article.source.publishedOn}>{materialDateLabel(article.source.publishedOn)}</time>. </>}
          {article.source.version && <>Версия: {article.source.version}. </>}
          Сверено с источником <time dateTime={article.source.reviewedOn}>{materialDateLabel(article.source.reviewedOn)}</time>.</p>
        <p><small>{READING_DISCLAIMER}</small></p>
      </article>)}
    </div>
  </section>;
}
