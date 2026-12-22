export interface CriterionDraft {
  name: string;
  score: string;
  description: string;
  scoring?: "partial" | "binary";
  verification?: unknown;
}

export const criteriaTab = "Критерии оценки";
export const maxCriteria = 50;
const limit = 1_000_000;

export function readCriteria(text = ""): CriterionDraft[] | null {
  if (!text.trim()) return [];
  try {
    const source = text.trim().replace(/^```json\r?\n([\s\S]*)```$/, "$1");
    const data = JSON.parse(source);
    if (Object.keys(data).length !== 1 || !Array.isArray(data.criteria) ||
        !data.criteria.length || data.criteria.length > maxCriteria) return null;
    const rows: CriterionDraft[] = [];
    for (const row of data.criteria) {
      if (typeof row?.name !== "string" || typeof row.max_score !== "number" ||
          (row.description != null && typeof row.description !== "string") ||
          Object.keys(row).some(key => !["name", "max_score", "description", "scoring", "verification"].includes(key)))
        return null;
      const { max_score, description, ...rest } = row;
      rows.push({ ...rest, score: String(max_score), description: description ?? "" });
    }
    return rows;
  } catch {
    return null;
  }
}

export function buildRubric(rows: CriterionDraft[]) {
  const criteria = rows.map(({ name, score, description, ...extra }) => ({
    ...extra,
    name: name.trim(),
    max_score: Number(score.replace(",", ".")),
    ...(description.trim() && { description: description.trim() }),
  }));
  const total = criteria.reduce((sum, row) => sum + row.max_score, 0);
  const names = new Set<string>();
  const errors = criteria.map(({ name, max_score, description }, i) => {
    const duplicate = names.has(name);
    names.add(name);
    if (!name || [...name].length > 500) return "Введите название до 500 символов.";
    if (duplicate) return "Критерий с таким названием уже есть.";
    if (!/^(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:e[+-]?\d+)?$/i.test(rows[i].score.trim()) ||
        !Number.isFinite(max_score) || max_score < 0 || max_score > limit)
      return "Укажите балл от 0 до 1 000 000.";
    if (description && [...description].length > 4000) return "Сократите описание до 4000 символов.";
  });
  const error = errors.find(Boolean) ||
    (rows.length && (total <= 0 || total > limit)
      ? "Сумма баллов должна быть больше нуля и не превышать 1 000 000."
      : undefined);
  return { total, errors, error, text: rows.length && !error ? JSON.stringify({ criteria }) : "" };
}
