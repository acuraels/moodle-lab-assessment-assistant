import { useEffect, useState, type ReactNode } from "react";
import { matchPath, Navigate, useLocation, useNavigate } from "react-router";
import { useRuntime } from "./runtime";
import { Icon } from "../components/ui/Icon";

export function SessionGate({ children }: { children: ReactNode }) {
  const runtime = useRuntime();
  const { pathname } = useLocation();
  if (runtime.mode === "demo") return children;
  if (runtime.user) {
    const target =
      runtime.user.role === "instructor" ? "/teacher" : "/student/check";
    if (
      pathname === "/" ||
      pathname === "/index.html" ||
      (runtime.user.role === "student" && pathname.startsWith("/teacher")) ||
      (runtime.user.role === "instructor" && pathname.startsWith("/student"))
    )
      return <Navigate to={target} replace />;
    return (
      <PostLoginRoute key={runtime.epoch} target={target}>
        {children}
      </PostLoginRoute>
    );
  }
  return (
    <div className="session-screen">
      <section className="work-panel session-panel">
        <span className="lab-icon">
          <Icon name="shield" />
        </span>
        {runtime.loading ? (
          <p role="status">Проверяем сессию…</p>
        ) : runtime.ended ? (
          <>
            <h1>Сессия завершена</h1>
            <p>Чтобы войти снова, откройте лабораторную работу в курсе Moodle.</p>
          </>
        ) : runtime.error ? (
          <>
            <h1>Не удалось открыть лабораторную</h1>
            <p role="alert">{runtime.error}</p>
            <p>Откройте лабораторную работу заново из курса в Moodle.</p>
          </>
        ) : (
          <DemoEntry />
        )}
      </section>
    </div>
  );
}

function DemoEntry() {
  const { startDemo } = useRuntime();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [pending, setPending] = useState<{
    path: string;
    data: typeof import("../data/mockData");
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  // Mount the workspace only after the router has committed the selected URL.
  useEffect(() => {
    if (pending?.path === pathname) startDemo(pending.data);
  }, [pending, pathname, startDemo]);

  async function openDemo(path: string) {
    setLoading(true);
    setFailed(false);
    try {
      const data = await import("../data/mockData");
      navigate(path, { replace: true });
      setPending({ path, data });
    } catch {
      setLoading(false);
      setFailed(true);
    }
  }
  return (
    <>
      <h1>Доступна только демонстрационная версия</h1>
      <p>Сайт открыт без входа через Moodle. Чтобы работать со своими данными, откройте лабораторную работу в курсе Moodle.</p>
      <p className="muted">В демонстрации используются тестовые данные. Изменения не сохраняются, работы не отправляются преподавателю.</p>
      <div className="integration-actions">
        <button className="secondary-button" disabled={loading} onClick={() => openDemo("/teacher")}>
          Демо преподавателя
        </button>
        <button className="secondary-button" disabled={loading} onClick={() => openDemo("/student/check")}>
          Демо студента
        </button>
      </div>
      {loading && <p role="status">Загружаем демонстрацию…</p>}
      {failed && <p role="alert">Не удалось загрузить демонстрацию. Обновите страницу и попробуйте снова.</p>}
    </>
  );
}

function PostLoginRoute({
  children,
  target,
}: {
  children: ReactNode;
  target: string;
}) {
  const location = useLocation();
  const [entryKey] = useState(location.key);
  const { freshSession } = useRuntime();
  const known = [
    "/teacher",
    "/teacher/settings",
    "/teacher/submissions/:id",
    "/student",
    "/student/check",
  ].some((path) => matchPath(path, location.pathname));
  // Only a fresh sign-in falls back from an unknown URL. Valid deep links survive,
  // and subsequent unknown navigation still reaches the normal 404 page.
  if (freshSession && location.key === entryKey && !known)
    return <Navigate to={target} replace />;
  return children;
}
