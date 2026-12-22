import type { SettingsTab, SubmissionStatus } from "../types";

export const statusClass: Record<SubmissionStatus, string> = {
  "Проверено ИИ": "ai",
  Принято: "accepted",
  "На доработку": "revision",
  "В обработке": "processing",
  "Ошибка проверки": "revision",
};

export const settingsTabs: SettingsTab[] = [
  "Методичка",
  "Критерии оценки",
  "Системные инструкции",
  "Эталонная работа",
];
export const settingsPlaceholders: Record<SettingsTab, string> = {
  Методичка: "Введите текст методички…",
  "Критерии оценки": "Перечислите критерии оценки…",
  "Системные инструкции": "Введите инструкции для ассистента…",
  "Эталонная работа": "Введите текст эталонной работы…",
};
