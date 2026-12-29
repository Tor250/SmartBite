export type Ingredient = { name: string; quantity: string | null };

function oneLine(text: string) {
  return text.replace(/\s+/gu, " ").trim();
}

function normalized(name: string) {
  return oneLine(name).toLowerCase();
}

// undefined: запасы не указывались или рецепт открыл другой человек.
// [] при известных запасах: сервер не нашёл недостающих ингредиентов.
export function initialMarks(ingredients: readonly Ingredient[], missing?: readonly string[]): boolean[] {
  const names = ingredients.map(item => normalized(item.name));
  const needed = missing && new Set(missing.map(normalized));
  // Для старых записей с несовпадающими названиями не угадываем состав запаса.
  if (needed && [...needed].every(name => names.includes(name))) {
    return names.map(name => !needed.has(name));
  }
  return names.map(name => name === "вода" || name === "кипяток");
}

export function shoppingText(ingredients: readonly Ingredient[], marked: readonly boolean[]): string {
  // Одинаковый продукт может понадобиться для разных частей блюда в разных единицах.
  return ingredients.flatMap(({ name, quantity }, index) => {
    if (marked[index]) return [];
    const amount = oneLine(quantity ?? "");
    return ["• " + oneLine(name) + (amount ? " — " + amount : "")];
  }).join("\n");
}
