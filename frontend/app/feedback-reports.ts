export const FEEDBACK_PAGE_SIZE = 20;

export type FeedbackKindFilter = "all" | "feedback" | "problem";
export type FeedbackStatusFilter = "all" | "new" | "in_progress" | "closed";
export type FeedbackFilters = { kind: FeedbackKindFilter; processing_status: FeedbackStatusFilter; page: number };
export type PersonalFeedbackItem = {
  id: number; kind: "feedback" | "problem"; comment: string; created_at: string;
  processing_status: "new" | "in_progress" | "closed";
  processing_updated_at: string | null; input_attached: boolean;
};
export type PersonalFeedbackPage = {
  items: PersonalFeedbackItem[]; total: number; page: number; page_size: number; retention_days: number;
};
export type FeedbackViewState = { status: "loading" }
  | { status: "ready"; data: PersonalFeedbackPage }
  | { status: "error"; authRequired: boolean };
export type StoredFeedbackState = FeedbackViewState & { owner: string; query: string; revision: number };

export function readFeedbackFilters(params: Pick<URLSearchParams, "get">): FeedbackFilters {
  const kind = params.get("kind"), status = params.get("status"), page = params.get("page") || "1";
  return {
    kind: kind === "feedback" || kind === "problem" ? kind : "all",
    processing_status: status === "new" || status === "in_progress" || status === "closed" ? status : "all",
    page: /^\d{1,4}$/.test(page) && Number(page) >= 1 && Number(page) <= 5000 ? Number(page) : 1,
  };
}

export function feedbackApiPath(filters: FeedbackFilters): string {
  const params = new URLSearchParams({ page: String(filters.page), page_size: String(FEEDBACK_PAGE_SIZE) });
  if (filters.kind !== "all") params.set("kind", filters.kind);
  if (filters.processing_status !== "all") params.set("processing_status", filters.processing_status);
  return "/api/feedback/mine?" + params.toString();
}

export function feedbackPagePath(filters: FeedbackFilters): string {
  const params = new URLSearchParams();
  if (filters.kind !== "all") params.set("kind", filters.kind);
  if (filters.processing_status !== "all") params.set("status", filters.processing_status);
  if (filters.page > 1) params.set("page", String(filters.page));
  const query = params.toString();
  return "/feedback" + (query ? "?" + query : "");
}

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
function exactKeys(value: Record<string, unknown>, keys: string[]): boolean {
  const actual = Object.keys(value);
  return actual.length === keys.length && actual.every((key) => keys.includes(key));
}
function integer(value: unknown, min: number, max: number): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max;
}
function timestamp(value: unknown): value is string {
  if (typeof value !== "string" || !/^(?!0000)\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value)) return false;
  const milliseconds = Date.parse(value.replace(/(\.\d{3})\d+(?=Z|\+00:00$)/, "$1"));
  return Number.isFinite(milliseconds) && new Date(milliseconds).toISOString().slice(0, 19) === value.slice(0, 19);
}
function invalid(): never { throw new Error("Некорректный список обращений."); }

export function decodeFeedbackPage(value: unknown, requested: FeedbackFilters): PersonalFeedbackPage {
  if (!record(value) || !exactKeys(value, ["items", "total", "page", "page_size", "retention_days"])
    || !integer(value.total, 0, 5000) || !integer(value.page, 1, 5000) || value.page !== requested.page || value.page_size !== FEEDBACK_PAGE_SIZE
    || !integer(value.retention_days, 1, 365) || !Array.isArray(value.items)
    || value.items.length > FEEDBACK_PAGE_SIZE || value.items.length > value.total) invalid();
  const ids = new Set<number>();
  const items = value.items.map((row: unknown): PersonalFeedbackItem => {
    if (!record(row) || !exactKeys(row, ["id", "kind", "comment", "created_at", "processing_status", "processing_updated_at", "input_attached"])
      || !integer(row.id, 1, Number.MAX_SAFE_INTEGER) || ids.has(row.id)
      || row.kind !== "feedback" && row.kind !== "problem"
      || row.processing_status !== "new" && row.processing_status !== "in_progress" && row.processing_status !== "closed"
      || typeof row.comment !== "string" || row.comment.length > 4000 || [...row.comment].length < 1 || [...row.comment].length > 2000
      || !timestamp(row.created_at) || row.processing_updated_at !== null && !timestamp(row.processing_updated_at)
      || typeof row.input_attached !== "boolean"
      || requested.kind !== "all" && requested.kind !== row.kind
      || requested.processing_status !== "all" && requested.processing_status !== row.processing_status) invalid();
    ids.add(row.id);
    return { id: row.id, kind: row.kind, comment: row.comment, created_at: row.created_at,
      processing_status: row.processing_status, processing_updated_at: row.processing_updated_at,
      input_attached: row.input_attached };
  });
  return { items, total: value.total, page: requested.page, page_size: FEEDBACK_PAGE_SIZE, retention_days: value.retention_days };
}

export function visibleFeedbackState(state: StoredFeedbackState | null, owner: string, query: string, revision: number): FeedbackViewState {
  if (!owner || !state || state.owner !== owner || state.query !== query || state.revision !== revision) return { status: "loading" };
  if (state.status === "ready") return { status: "ready", data: state.data };
  if (state.status === "error") return { status: "error", authRequired: state.authRequired };
  return { status: "loading" };
}

export const FEEDBACK_STATUS_LABELS = { new: "Принято", in_progress: "В работе", closed: "Закрыто" } as const;
