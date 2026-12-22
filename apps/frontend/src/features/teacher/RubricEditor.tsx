import { maxCriteria, type CriterionDraft, type buildRubric } from "./rubric";
import "./rubric.css";

interface Props {
  rows: CriterionDraft[];
  result: ReturnType<typeof buildRubric>;
  onChange: (rows: CriterionDraft[]) => void;
}

export function RubricEditor({ rows, result, onChange }: Props) {
  function update(index: number, patch: Partial<CriterionDraft>) {
    onChange(rows.map((row, i) => i === index ? { ...row, ...patch } : row));
  }
  return (
    <div className="rubric">
      {rows.map((row, i) => (
        <fieldset key={i}>
          <div className="rubric-line">
            <strong>Критерий {i + 1}</strong>
            <button type="button" aria-label={`Удалить критерий ${i + 1}`}
              onClick={() => onChange(rows.filter((_, index) => index !== i))}>
              Удалить
            </button>
          </div>
          <div className="rubric-fields">
            <label>Название
              <input value={row.name} maxLength={500} placeholder="Корректность решения"
                onChange={e => update(i, { name: e.target.value })} />
            </label>
            <label>Максимальный балл
              <input inputMode="decimal" value={row.score} placeholder="5"
                onChange={e => update(i, { score: e.target.value })} />
            </label>
          </div>
          <label>Описание (необязательно)
            <textarea rows={2} maxLength={4000} value={row.description}
              placeholder="Что проверить и за что начислить баллы?"
              onChange={e => update(i, { description: e.target.value })} />
          </label>
          {row.scoring === "binary" && <p>Только ноль или полный балл.{row.verification != null && " Настроена автоматическая проверка."}</p>}
          {result.errors[i] && <p role="alert">{result.errors[i]}</p>}
        </fieldset>
      ))}
      <div className="rubric-line">
        <button type="button" className="secondary-button" disabled={rows.length >= maxCriteria}
          onClick={() => onChange([...rows, { name: "", score: "", description: "" }])}>
          + Добавить критерий
        </button>
        <strong>Всего баллов — {Number.isFinite(result.total) ? result.total.toLocaleString("ru-RU", { maximumSignificantDigits: 15 }) : "—"}</strong>
      </div>
      {rows.length === maxCriteria && <p>Можно добавить не более 50 критериев.</p>}
      {result.error && !result.errors.some(Boolean) && <p role="alert">{result.error}</p>}
    </div>
  );
}
