import { Icon } from "../../components/ui/Icon";
import { RequestState } from "../../components/ui/RequestState";
import { formatDate, statusLabels, submissionLabel } from "../../api/format";
import type { useStudentAttempt } from "./useStudentAttempt";
export function AttemptFeedback({
  state,
}: {
  state: ReturnType<typeof useStudentAttempt>;
}) {
  const { attempt, result } = state;
  const score = result?.score ?? attempt?.ai_score;
  const maxScore = result?.max_score ?? attempt?.ai_max_score;
  const canSubmit = attempt && attempt.status !== "accepted";
  return (
    <>
      <RequestState
        loading={state.loading}
        error={state.error}
        retry={state.retry}
      />
      {!attempt && !state.loading && !state.error && (
        <>
          <p>Выберите попытку в истории или загрузите новый PDF/DOCX.</p>
          <div className="feedback-placeholder">
            <Icon name="file" size={43} />
            <span>Здесь появится результат проверки</span>
          </div>
        </>
      )}
      {attempt && (
        <>
          <p>
            {state.sent
              ? submissionLabel(statusLabels[attempt.status])
              : statusLabels[attempt.status]}
          </p>
          {attempt.final_score != null && (
            <div className="student-score-card">
              <span>Итоговая оценка преподавателя</span>
              <div className="student-score-value">
                <strong>{attempt.final_score}</strong>
                {attempt.final_max_score != null && <span>/ {attempt.final_max_score} баллов</span>}
              </div>
            </div>
          )}
          {attempt.status === "ai_failed" ? (
            <div className="ai-result">
              <p>
                {result?.error?.message ||
                  "ИИ не смог завершить проверку."}
              </p>
              <p>
                Работа сохранена.{" "}
                {state.sent
                  ? "Вы можете повторить проверку. Работа останется у преподавателя."
                  : "Повторите проверку или сдайте работу преподавателю без проверки ИИ."}
              </p>
              <button
                className="secondary-button"
                disabled={state.operation.busy}
                onClick={state.retryCheck}
              >
                Проверить повторно
              </button>
            </div>
          ) : attempt.status === "processing" ? (
            <div className="feedback-placeholder">
              <Icon name="clock" size={43} />
              <span>
                {state.sent
                  ? "Проверка ИИ продолжается."
                  : "Можно сдать работу сейчас. Проверка ИИ продолжится в фоне."}
              </span>
            </div>
          ) : score != null || result?.conclusion || attempt.ai_conclusion ? (
            <>
              <div className="student-score-card">
                <span>Предварительная оценка ИИ</span>
                <div className="student-score-value">
                  <strong>{score ?? "—"}</strong>
                  {maxScore != null && <span>/ {maxScore} баллов</span>}
                </div>
                {score != null && maxScore != null && maxScore > 0 && (
                  <progress
                    value={score}
                    max={maxScore}
                    aria-label={`Оценка ${score} из ${maxScore}`}
                  />
                )}
                <p>
                  {result?.conclusion ||
                    attempt.ai_conclusion ||
                    "Заключение отсутствует."}
                </p>
              </div>
              {!result?.criteria.length && (
                <p className="muted small">
                  Баллы по отдельным критериям не выставлены. Доступные
                  замечания приведены в заключении.
                </p>
              )}
              {result?.criteria.map((criterion, index) => (
                <div className="checklist" key={index}>
                  <Icon name="file" />
                  <div>
                    <strong>
                      {typeof criterion.name === "string"
                        ? criterion.name
                        : `Критерий ${index + 1}`}
                    </strong>
                    <p>
                      {typeof criterion.score === "number"
                        ? criterion.score
                        : "Нет балла"}
                      {typeof criterion.max_score === "number" &&
                        ` / ${criterion.max_score}`}
                    </p>
                    {typeof criterion.comment === "string" && (
                      <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                        {criterion.comment}
                      </p>
                    )}
                  </div>
                </div>
              ))}
            </>
          ) : null}
          {attempt.teacher_comment && (
            <div className="ai-result">
              <h3>Комментарий преподавателя</h3>
              <p>{attempt.teacher_comment}</p>
            </div>
          )}
          <button
            className="secondary-button"
            disabled={
              !canSubmit ||
              state.operation.busy ||
              (state.sent && attempt.status !== "returned_for_revision")
            }
            onClick={state.submit}
          >
            {attempt.status === "returned_for_revision"
              ? "Отправить повторно"
              : state.sent
                ? "Отправлено преподавателю"
                : attempt.status === "ai_failed" || attempt.status === "processing"
                  ? "Сдать без проверки ИИ"
                  : "Отправить преподавателю"}
            <Icon name="arrow" size={16} />
          </button>
          {state.sent && (
            <p className="muted small">
              Отправлено преподавателю
              {attempt.teacher_submitted_at
                ? `: ${formatDate(attempt.teacher_submitted_at)}`
                : ""}
              .
            </p>
          )}
          {!state.loading && (
            <div className="integration-actions">
              <button className="text-button" onClick={state.retry}>
                Обновить статус
              </button>
            </div>
          )}
        </>
      )}
    </>
  );
}
