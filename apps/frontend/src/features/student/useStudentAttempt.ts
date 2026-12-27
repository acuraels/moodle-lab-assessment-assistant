import { useCallback, useEffect, useState } from "react";
import { useRuntime } from "../../app/runtime";
import {
  createAttempt,
  getAttempt,
  getAttempts,
  getResult,
  retryAI,
  submitAttempt,
} from "../../api/endpoints";
import { useResource } from "../../hooks/useResource";
import { useOperation } from "../../hooks/useOperation";
import { errorMessage } from "../../api/client";
import type { AIResult, Attempt } from "../../api/types";

export function useStudentAttempt(notify: (message: string) => void) {
  const { mode, api, labId } = useRuntime();
  const enabled = mode === "api";
  const [page, setPage] = useState(1);
  const [selection, setSelection] = useState<string | null | undefined>(
    undefined,
  );
  const [historyRevision, setHistoryRevision] = useState(0);
  const [pollRevision, setPollRevision] = useState(0);
  const [state, setState] = useState<{
    key: string;
    attempt?: Attempt;
    result?: AIResult;
    error?: string;
  }>({ key: "" });
  const operation = useOperation();
  const loadHistory = useCallback(
    async (signal: AbortSignal) => {
      const response = await getAttempts(api!, labId, page, signal);
      if (!signal.aborted)
        setSelection((current) =>
          current === undefined ? response.items[0]?.id || null : current,
        );
      return response;
    },
    [api, labId, page],
  );
  const history = useResource(
    loadHistory,
    enabled,
    `${labId}:${page}:${historyRevision}`,
  );
  const key = `${selection}:${pollRevision}`;
  useEffect(() => {
    if (!enabled || !api || !selection) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const deadline = Date.now() + 120000;
    async function poll() {
      try {
        const attempt = await getAttempt(api!, selection!, controller.signal);
        let result: AIResult;
        try {
          result = await getResult(api!, selection!, controller.signal);
        } catch (error) {
          if (!controller.signal.aborted)
            setState({ key, attempt, error: errorMessage(error) });
          return;
        }
        if (controller.signal.aborted) return;
        const current = { ...attempt, status: result.status };
        if (result.status === "processing" && Date.now() >= deadline) {
          setState({
            key,
            attempt: current,
            result,
            error:
              "Автоматическое обновление приостановлено. Работа сохранена, проверка продолжается в фоне. Обновите статус позднее.",
          });
          return;
        }
        setState({ key, attempt: current, result });
        if (result.status === "processing")
          timer = setTimeout(() => void poll(), 3000);
        else setHistoryRevision((value) => value + 1);
      } catch (error) {
        if (!controller.signal.aborted)
          setState((previous) => ({
            ...(previous.key === key ? previous : {}),
            key,
            error: errorMessage(error),
          }));
      }
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [api, enabled, selection, key]);
  const current = state.key === key ? state : undefined;
  const upload = (file: File) => {
    if (!api) return;
    void operation.run(
      (signal) => createAttempt(api, labId, file, signal),
      (attempt) => {
        setSelection(attempt.id);
        setPage(1);
        setHistoryRevision((value) => value + 1);
        setState({ key: `${attempt.id}:${pollRevision}`, attempt });
        notify(
          "Работа загружена. Проверка началась.",
        );
      },
    );
  };
  const retry = () => setPollRevision((value) => value + 1);
  const retryCheck = () => {
    if (!api || !selection || current?.attempt?.status !== "ai_failed") return;
    void operation.run(
      (signal) => retryAI(api, selection, signal),
      () => {
        retry();
        setHistoryRevision((value) => value + 1);
        notify("Повторная проверка запущена.");
      },
    );
  };
  const submit = () => {
    if (!api || !selection || !current?.attempt || current.attempt.status === "accepted")
      return;
    void operation.run(
      async (signal) => {
        await submitAttempt(api, selection, signal);
        return getAttempt(api, selection, signal);
      },
      (attempt) => {
        if (attempt.status === "processing") retry();
        else setState((previous) =>
          previous.key === key ? { ...previous, attempt } : previous,
        );
        notify("Сервер подтвердил отправку преподавателю.");
        setHistoryRevision((value) => value + 1);
      },
    );
  };
  return {
    history,
    page,
    changePage: (next: number) => {
      setSelection(undefined);
      setPage(next);
    },
    selection,
    select: (id: string) => setSelection(id),
    newAttempt: () => setSelection(null),
    upload,
    submit,
    retryCheck,
    operation,
    attempt: current?.attempt,
    result: current?.result,
    error: current?.error,
    loading: enabled && !!selection && !current?.attempt && !current?.error,
    retry,
    sent: current?.attempt?.teacher_submitted === true,
  };
}
