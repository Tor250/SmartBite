// Ссылка не заменяет текст: не запрашиваем внешние страницы и не передаём параметры ссылок.
export function cleanReference(text: string) {
  return text.replace(/\r\n?/g, "\n")
    .replace(/\[([^\]\n]+)\]\(https?:\/\/[^\s)]+\)/gi, "$1")
    .replace(/(?:https?:\/\/|www\.)[^\s]+/gi, "")
    .replace(/[\u0000-\u0009\u000b-\u001f\u007f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g, " ")
    .split("\n").map(line => line.replace(/\s+/g," ").trim()).filter(Boolean).join("\n");
}

export function referenceDraft(original: string, source: string, change: string) {
  const clean = cleanReference(source);
  const target = cleanReference(change);
  if (!clean || !/\p{L}/u.test(clean)) return { error: "Вставьте сам рецепт: состав или шаги приготовления." };
  if (/<[a-z][^>]*>/i.test(clean)) return { error: "Вставьте обычный текст без разметки страницы." };
  const draft = [
    "Адаптируй рецепт под мои условия. Сохрани идею блюда, соблюдай исключения и доступную технику.",
    "Исходный рецепт:\n" + clean,
    target && "Изменить: " + target,
    original.trim() && "Мои пожелания:\n" + original.trim(),
  ].filter(Boolean).join("\n");
  const extra = draft.length - 1000;
  if (extra > 0) return { error: "Сократите текст ещё на " + extra + " симв. В запрос помещается 1000.", draft };
  return { draft };
}
