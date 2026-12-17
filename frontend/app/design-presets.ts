export const DESIGN_PRESETS = {
  editorial: { label: "Редакционный" },
} as const;

export type DesignId = keyof typeof DESIGN_PRESETS;

export const DEFAULT_DESIGN: DesignId = "editorial";
