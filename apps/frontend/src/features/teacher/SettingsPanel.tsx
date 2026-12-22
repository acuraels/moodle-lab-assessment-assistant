import { useDemoSession } from "../../app/useDemoSession";
import { Icon } from "../../components/ui/Icon";
import { settingsTabs, settingsPlaceholders } from "../../data/ui";
import { isSupportedFile, openFilePicker } from "../../utils/files";
import { useCallback, useState } from "react";
import { useResource } from "../../hooks/useResource";
import { ApiError } from "../../api/client";
import { useRuntime } from "../../app/runtime";
import { useOperation } from "../../hooks/useOperation";
import {
  deleteMaterial,
  downloadFile,
  getMaterials,
  saveMaterials,
  uploadMaterial,
} from "../../api/endpoints";
import type { AISettings, MaterialField, Materials } from "../../api/types";
import { RequestState } from "../../components/ui/RequestState";
import { Modal } from "../../components/ui/Modal";
import type { SettingsTab } from "../../types";
import { RubricEditor } from "./RubricEditor";
import { buildRubric, criteriaTab, readCriteria } from "./rubric";
const fields: Record<SettingsTab, MaterialField> = {
  Методичка: "methodical_guide",
  "Критерии оценки": "grading_criteria",
  "Системные инструкции": "system_instructions",
  "Эталонная работа": "reference_work",
};
export function SettingsPanel() {
  const { mode, api, labId } = useRuntime();
  const load = useCallback(
    (signal: AbortSignal) => getMaterials(api!, labId, signal),
    [api, labId],
  );
  const resource = useResource(load, mode === "api", labId);
  if (mode === "api" && !resource.data)
    return (
      <section className="settings-panel work-panel">
        <RequestState
          loading={resource.loading}
          error={resource.error}
          retry={resource.retry}
        />
      </section>
    );
  return <SettingsEditor key={`${mode}:${labId}`} initial={resource.data} />;
}

function settingsDraft(initial?: AISettings) {
  const text: Partial<Record<SettingsTab, string>> = {};
  const files: Partial<Record<SettingsTab, string>> = {};
  const ids: Partial<Record<SettingsTab, string>> = {};
  for (const tab of settingsTabs) {
    const material = initial?.[fields[tab]];
    text[tab] = material?.text ?? "";
    files[tab] = material?.file?.name;
    ids[tab] = material?.file?.file_id;
  }
  return { text, files, ids };
}

function SettingsEditor({ initial }: { initial?: AISettings }) {
  const { mode, api, labId } = useRuntime();
  const demo = mode === "demo";
  const operation = useOperation();
  const [confirm, setConfirm] = useState<"save" | "delete" | null>(null);
  const [savedVersion, setSavedVersion] = useState(initial?.version ?? 0);
  const [apiInstructions, setApiInstructions] = useState(
    () => settingsDraft(initial).text,
  );
  const [apiFiles, setApiFiles] = useState(() => settingsDraft(initial).files);
  const [apiIds, setApiIds] = useState(() => settingsDraft(initial).ids);
  const session = useDemoSession();
  const {
    settingsTab,
    setSettingsTab,
    instructions: draft,
    setInstructions,
    settingsFiles,
    setSettingsFiles,
    toast,
    materialIds,
    setMaterialIds,
  } = demo
    ? session
    : {
        ...session,
        instructions: apiInstructions,
        setInstructions: setApiInstructions,
        settingsFiles: apiFiles,
        setSettingsFiles: setApiFiles,
        materialIds: apiIds,
        setMaterialIds: setApiIds,
      };
  const [rows, setRows] = useState(() => readCriteria(draft[criteriaTab]));
  const [asText, setAsText] = useState(rows === null);
  const [criteriaText, setCriteriaText] = useState(rows === null ? draft[criteriaTab] ?? "" : "");
  const isCriteria = settingsTab === criteriaTab;
  const rubric = buildRubric(rows ?? []);
  const rubricError = !asText && !settingsFiles[criteriaTab] && rubric.error;
  const instructions = {
    ...draft,
    [criteriaTab]: settingsFiles[criteriaTab] ? "" : asText ? criteriaText : rubric.text,
  };
  const complete = settingsTabs.some(
    (tab) => materialIds[tab] || instructions[tab]?.trim(),
  );
  const checkVersion = async (signal: AbortSignal) => {
    const latest = await getMaterials(api!, labId, signal);
    if (latest.version !== savedVersion)
      throw new ApiError(409, "SETTINGS_CHANGED");
  };
  const clearDraftFile = () => {
    setMaterialIds((values) => ({ ...values, [settingsTab]: undefined }));
    setSettingsFiles((values) => ({ ...values, [settingsTab]: undefined }));
  };
  const chooseFile = (file?: File) => {
    if (!file || operation.busy) return;
    if (!isSupportedFile(file, true)) {
      toast("Выберите файл PDF, DOCX или TXT");
      return;
    }
    if (demo)
      setSettingsFiles((files) => ({ ...files, [settingsTab]: file.name }));
    else {
      if (file.size > 20 * 1024 * 1024) {
        toast("Файл слишком большой. Допустимо до 20 МБ.");
        return;
      }
      const tab = settingsTab;
      void operation.run(
        (signal) => uploadMaterial(api!, labId, fields[tab], file, signal),
        (uploaded) => {
          setSettingsFiles((values) => ({ ...values, [tab]: uploaded.name }));
          setMaterialIds((values) => ({ ...values, [tab]: uploaded.file_id }));
          setInstructions((values) => ({ ...values, [tab]: "" }));
          toast("Файл загружен. Сохраните настройки, чтобы применить изменения.");
        },
      );
    }
  };
  const apply = () => {
    if (confirm === "delete")
      void operation.run(
        async (signal) => {
          await checkVersion(signal);
          await deleteMaterial(api!, labId, fields[settingsTab], signal);
          return getMaterials(api!, labId, signal);
        },
        (response) => {
          setSavedVersion(response.version);
          clearDraftFile();
          if (isCriteria) {
            setRows([]);
            setCriteriaText("");
            setAsText(false);
          }
          setInstructions((values) => ({ ...values, [settingsTab]: "" }));
          setConfirm(null);
          toast("Материал удалён.");
        },
      );
    else if (complete && !rubricError) {
      const materials = Object.fromEntries(
        settingsTabs.map((tab) => [
          fields[tab],
          materialIds[tab]
            ? { file_id: materialIds[tab] }
            : instructions[tab]?.trim()
              ? { text: instructions[tab]! }
              : null,
        ]),
      ) as Materials;
      void operation.run(
        async (signal) => {
          await checkVersion(signal);
          return saveMaterials(api!, labId, materials, signal);
        },
        (response) => {
          setSavedVersion(response.version);
          setConfirm(null);
          toast("Настройки сохранены.");
        },
      );
    }
  };
  return (
    <section className="settings-panel work-panel">
      <div className="section-intro">
        <span className="lab-icon">
          <Icon name="spark" size={24} />
        </span>
        <div>
          <h2>На что ориентироваться ассистенту?</h2>
          <p>Добавьте материалы и критерии для проверки работ.</p>
        </div>
      </div>
      <div className="settings-tabs">
        {settingsTabs.map((t, i) => (
          <button
            key={t}
            disabled={operation.busy}
            className={settingsTab === t ? "selected" : ""}
            onClick={() => setSettingsTab(t)}
          >
            <span>0{i + 1}</span>
            {t}
            {(instructions[t]?.trim() || settingsFiles[t]) && (
              <Icon name="check" size={15} />
            )}
          </button>
        ))}
      </div>
      <h3>{settingsTab}</h3>
      <p className="muted">{isCriteria
        ? "Добавьте критерии с баллами или загрузите документ. Файл заменит введённые критерии."
        : "Добавьте текст или документ и сохраните настройки."}</p>
      <label
        className="upload-zone"
        tabIndex={operation.busy ? -1 : 0}
        onKeyDown={openFilePicker}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          chooseFile(e.dataTransfer.files[0]);
        }}
      >
        <Icon name="upload" size={29} />
        <strong>
          {settingsFiles[settingsTab] || "Нажмите, чтобы загрузить документ"}
        </strong>
        <span>PDF, DOCX или TXT</span>
        <input
          type="file"
          accept=".pdf,.docx,.txt"
          disabled={operation.busy}
          onChange={(e) => {
            chooseFile(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </label>
      {!demo && materialIds[settingsTab] && (
        <div className="integration-actions">
          <button
            className="text-button"
            disabled={operation.busy}
            onClick={() =>
              void operation.run(
                (signal) =>
                  downloadFile(
                    api!,
                    materialIds[settingsTab]!,
                    settingsFiles[settingsTab]!,
                    signal,
                  ),
                () => toast("Файл получен. Скачивание начато."),
              )
            }
          >
            Скачать материал
          </button>
          <button
            className="text-button"
            disabled={operation.busy}
            onClick={clearDraftFile}
          >
            Убрать файл из черновика
          </button>
        </div>
      )}
      {isCriteria ? (
        settingsFiles[criteriaTab] ? (
          demo && <button className="rubric-mode" onClick={clearDraftFile}>Убрать файл из черновика</button>
        ) : (
          <fieldset disabled={operation.busy}>
            <button type="button" className="rubric-mode" onClick={() => setAsText(!asText)}>
              {asText ? "Перейти к критериям с баллами" : "Использовать текст без баллов"}
            </button>
            {asText ? (
              <textarea rows={6} aria-label="Критерии без баллов"
                placeholder="Опишите требования для качественной обратной связи"
                value={criteriaText} onChange={e => setCriteriaText(e.target.value)} />
            ) : (
              <RubricEditor rows={rows ?? []} result={rubric} onChange={setRows} />
            )}
            {(asText ? rows?.length : criteriaText.trim()) ? (
              <p className="rubric-warning">При сохранении настройки из другого режима будут заменены.</p>
            ) : null}
          </fieldset>
        )
      ) : (
        <>
          <div className="or-divider">
            <span />
            или добавьте текст
            <span />
          </div>
          <textarea
            rows={6}
            aria-label={settingsTab}
            placeholder={settingsPlaceholders[settingsTab]}
            value={draft[settingsTab] || ""}
            disabled={operation.busy || (!demo && !!materialIds[settingsTab])}
            onChange={(e) =>
              setInstructions({ ...draft, [settingsTab]: e.target.value })
            }
          />
        </>
      )}
      {!isCriteria && rubricError && (
        <p className="rubric-warning" role="alert">Проверьте вкладку «Критерии оценки». {rubricError}</p>
      )}
      {!demo && (
        <div className="integration-actions">
          <button
            className="text-button"
            disabled={operation.busy}
            onClick={() => setConfirm("delete")}
          >
            Удалить «{settingsTab}»
          </button>
        </div>
      )}
      {!confirm && <RequestState error={operation.error} />}
      <div className="settings-footer">
        <span>
          <Icon name="shield" size={16} />{" "}
          Настройки преподавателя
        </span>
        <button
          className="primary-button"
          disabled={operation.busy || !!rubricError || (!demo && !complete)}
          onClick={() => {
            if (!demo) setConfirm("save");
            else if (complete || Object.values(settingsFiles).some(Boolean)) {
              setInstructions(instructions);
              toast("Настройки сохранены.");
            } else toast("Заполните хотя бы одно поле или загрузите файл");
          }}
        >
          Сохранить настройки
          <Icon name="check" size={17} />
        </button>
      </div>
      {confirm && (
        <Modal
          titleId="settings-confirm"
          onClose={() => {
            if (!operation.busy) setConfirm(null);
          }}
        >
          <button
            className="close-modal"
            aria-label="Закрыть"
            disabled={operation.busy}
            onClick={() => setConfirm(null)}
          >
            ×
          </button>
          <h2 id="settings-confirm">
            {confirm === "save"
              ? "Сохранить настройки?"
              : `Удалить «${settingsTab}»?`}
          </h2>
          <p>
            {confirm === "save"
              ? "Сохранить изменения в настройках проверки?"
              : "Удалённый материал нельзя будет восстановить."}
          </p>
          <RequestState error={operation.error} />
          <div className="modal-actions">
            <button
              className="secondary-button"
              disabled={operation.busy}
              onClick={() => setConfirm(null)}
            >
              Отмена
            </button>
            <button
              className="primary-button"
              disabled={operation.busy}
              onClick={apply}
            >
              {operation.busy
                ? "Сохраняем…"
                : confirm === "save"
                  ? "Подтвердить сохранение"
                  : "Удалить материал"}
            </button>
          </div>
        </Modal>
      )}
    </section>
  );
}
