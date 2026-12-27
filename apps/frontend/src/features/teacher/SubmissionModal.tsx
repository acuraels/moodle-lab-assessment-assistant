import { useState } from "react";
import { Icon } from "../../components/ui/Icon";
import { Modal } from "../../components/ui/Modal";
import { CriteriaAssessment } from "../../components/ui/CriteriaAssessment";
import { statusClass } from "../../data/ui";
import { submissionLabel } from "../../api/format";
import type { Notify, Submission, SubmissionStatus } from "../../types";
import type { AIResult, FinalGrade, SubmissionDetail } from "../../api/types";
import { useRuntime } from "../../app/runtime";
import { useDemoSession } from "../../app/useDemoSession";
import { downloadFile } from "../../api/endpoints";
import { useOperation } from "../../hooks/useOperation";
import { ServerCriteria } from "../../components/ui/ServerCriteria";
import { RequestState } from "../../components/ui/RequestState";
export function SubmissionModal({
  submission,
  onClose,
  onDecide,
  toast,
  detail,
  result,
  resultError,
  busy,
  error,
  retry,
  onCommentChange,
}: {
  submission: Submission;
  onClose: () => void;
  onDecide: (status: SubmissionStatus, comment: string, grade?: FinalGrade) => void;
  toast: Notify;
  detail?: SubmissionDetail;
  result?: AIResult;
  resultError?: string;
  busy?: boolean;
  error?: string;
  retry?: () => void;
  onCommentChange?: (comment: string) => void;
}) {
  const [comment, setComment] = useState(submission.comment ?? "");
  const { lab } = useDemoSession();
  const { mode, api } = useRuntime();
  const demo = mode === "demo";
  const aiScore = demo ? submission.score : detail?.ai_score;
  const aiMax = demo ? 100 : detail?.ai_max_score;
  const limit = demo ? 100 : detail?.grading_limit;
  const [gradeText, setGradeText] = useState(String(aiScore ?? ""));
  const [maxText, setMaxText] = useState("");
  const grade = gradeText.trim() ? Number(gradeText.replace(",", ".")) : null;
  const maximum = limit ?? (maxText.trim() ? Number(maxText.replace(",", ".")) : null);
  const needsGrade = submission.status === "Ошибка проверки" || submission.status === "В обработке";
  const accepted = submission.status === "Принято";
  const invalidGrade =
    (maximum !== null && !(maximum > 0 && maximum <= 1_000_000)) ||
    (grade === null
      ? needsGrade || aiScore != null || maximum !== null
      : !(grade >= 0 && grade <= (maximum ?? 1_000_000)));
  const download = useOperation();
  const labName = detail?.lab.title || lab.name;
  const files = demo
    ? Array.from({ length: submission.files || 0 }, (_, index) => ({
        id: String(index),
        name:
          index === 0
            ? "Отчёт по лабораторной.pdf"
            : `Приложение ${index}.docx`,
      }))
    : detail?.files || [];
  return (
    <Modal
      titleId="submission-title"
      className="detail-modal"
      onClose={onClose}
    >
      <button
        className="close-modal"
        onClick={() => onClose()}
        aria-label="Закрыть"
      >
        ×
      </button>
      <div className="eyebrow">
        РЕЗУЛЬТАТ ПРОВЕРКИ
      </div>
      <h2 id="submission-title">{submission.name}</h2>
      <p>
        {submission.group} · {labName}
        {!demo && ` · ${submission.date}`}
      </p>
      <span className={`status ${statusClass[submission.status]}`}>
        <span />
        {demo ? submission.status : submissionLabel(submission.status)}
      </span>
      <div className="detail-files">
        <h3>Файлы студента</h3>
        {files.map((file) => (
          <button
            key={file.id}
            disabled={download.busy}
            onClick={() =>
              demo
                ? toast(
                    "В демонстрации файл недоступен для скачивания.",
                  )
                : void download.run(
                    (signal) => downloadFile(api!, file.id, file.name, signal),
                    () => toast("Файл получен. Скачивание начато."),
                  )
            }
          >
            <Icon name="file" />
            <span>{file.name}</span>
            <Icon name="download" size={17} />
          </button>
        ))}
      </div>
      <RequestState error={download.error} />
      <div className="ai-result">
        <h3>
          <Icon name="spark" />
          Заключение ИИ{" "}
          <span>
            {aiScore != null
              ? `${aiScore}${aiMax != null ? ` / ${aiMax}` : ""}`
              : "Нет оценки"}
          </span>
        </h3>
        <p>
          {!demo
            ? (result?.status || detail?.status) === "ai_failed"
              ? result?.error?.message ||
                "Автоматическая проверка не завершилась. Этот статус не является оценкой качества работы."
              : result?.conclusion || detail?.ai_conclusion || "Заключение пока отсутствует."
            : submission.score === null
              ? "Оценка пока не выставлена."
              : submission.score < 70
                ? "Основные требования выполнены частично. Необходимо дополнить описание алгоритма и добавить выводы."
                : "Работа соответствует основным критериям. Структура отчёта и реализация алгоритма корректны. Рекомендуется проверить оформление выводов."}
        </p>
        {!demo && (
          <small>
            Автоматическая проверка предварительная. Окончательное решение принимает преподаватель.
          </small>
        )}
      </div>
      {demo ? (
        <CriteriaAssessment score={submission.score} />
      ) : (
        <>
          <RequestState error={resultError} retry={retry} />
          <ServerCriteria result={result} />
        </>
      )}
      {accepted ? (
        submission.score !== null && (
          <p>
            Итоговая оценка преподавателя — <strong>{submission.score}</strong>
            {submission.maxScore != null && ` / ${submission.maxScore}`}
          </p>
        )
      ) : (
        <div className="grade-fields">
          <label className="comment-label">
            Итоговая оценка{limit != null && ` (от 0 до ${limit})`}
            <input
              inputMode="decimal"
              value={gradeText}
              onChange={(event) => setGradeText(event.target.value)}
              disabled={busy}
              aria-invalid={invalidGrade}
              placeholder={needsGrade ? "Укажите балл" : "Балл"}
            />
          </label>
          {limit == null && (
            <label className="comment-label">
              Максимум (необязательно)
              <input
                inputMode="decimal"
                value={maxText}
                onChange={(event) => setMaxText(event.target.value)}
                disabled={busy}
                placeholder="Максимальный балл"
              />
            </label>
          )}
          {invalidGrade && (gradeText.trim() || maxText.trim()) && (
            <p className="grade-error">
              {grade === null
                ? "Укажите итоговый балл."
                : "Введите неотрицательный балл в пределах шкалы. Максимум должен быть положительным."}
            </p>
          )}
          {submission.status === "В обработке" && (
            <p>После принятия или возврата работы текущая проверка ИИ завершится без сохранения результата.</p>
          )}
        </div>
      )}
      <label className="comment-label">
        Комментарий преподавателя
        <textarea
          value={comment}
          onChange={(e) => {
            setComment(e.target.value);
            onCommentChange?.(e.target.value);
          }}
          rows={3}
          maxLength={10000}
          disabled={busy || accepted}
          placeholder="Добавьте обратную связь студенту…"
        />
      </label>
      <RequestState error={error} />
      {accepted ? (
        <p className="muted">Работа принята. Решение окончательное.</p>
      ) : (
        <div className="modal-actions">
          <button
            className="secondary-button"
            disabled={
              busy ||
              (!demo &&
                (!detail?.actions.can_return_for_revision || !comment.trim()))
            }
            title={
              !demo && !comment.trim()
                ? "Для возврата нужен комментарий"
                : undefined
            }
            onClick={() => onDecide("На доработку", comment)}
          >
            На доработку
          </button>
          <button
            className="primary-button"
            disabled={busy || invalidGrade || (!demo && !detail?.actions.can_accept)}
            onClick={() => onDecide("Принято", comment, {
              final_score: grade,
              final_max_score: grade === null ? null : maximum,
            })}
          >
            <Icon name="check" size={17} />
            Принять работу
          </button>
        </div>
      )}
    </Modal>
  );
}
