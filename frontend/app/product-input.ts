import { api } from "./api";

export type ParsedProducts = {
  products: string[];
  method: "empty" | "separators" | "single" | "dictionary";
};

export const PRODUCT_INPUT_HINT = "Для точности разделяйте продукты запятыми или переносами строк. Список без разделителей тоже можно отправить.";

export async function parseProductInput(text: string, signal?: AbortSignal): Promise<ParsedProducts> {
  if (!text.trim()) return { products: [], method: "empty" };
  return api<ParsedProducts>("/api/products/parse", {
    method: "POST",
    body: JSON.stringify({ text }),
    signal,
  });
}
