import { Icon } from "./Icon";
import { Modal } from "./Modal";
import { useRuntime } from "../../app/runtime";
export function HelpModal({ onClose }: { onClose: () => void }) {
  const { mode } = useRuntime();
  return (
    <Modal titleId="help-title" onClose={onClose}>
      <button
        className="close-modal"
        aria-label="Закрыть"
        onClick={() => onClose()}
      >
        ×
      </button>
      <span className="lab-icon">
        <Icon name="spark" />
      </span>
      <h2 id="help-title">Как пользоваться ассистентом</h2>
      <p>
        1. Преподаватель: настройте критерии проверки и просматривайте
        результаты лабораторных работ.
      </p>
      <p>
        {mode === "demo"
          ? "2. В демо студента можно загрузить PDF или DOCX и посмотреть пример результата. Для выбора другой роли выйдите из демо."
          : "2. Студент: загрузите PDF или DOCX в своей сессии и выберите попытку в истории."}
      </p>
      <p>
        3. Результат: изучите чек-лист, замечания и рекомендации по доработке
        работы.
      </p>
      <button className="primary-button" onClick={() => onClose()}>
        Понятно
      </button>
    </Modal>
  );
}
