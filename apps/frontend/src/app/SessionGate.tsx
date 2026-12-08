import { useState, type ReactNode } from "react";
import { matchPath, Navigate, useLocation } from "react-router";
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
        <h1>Лабораторная работа</h1>
        <p className="muted">Откройте лабораторную в Moodle, чтобы войти.</p>
        {runtime.loading ? (
          <p role="status">Проверяем сессию…</p>
        ) : (
          <>
            {runtime.error && <p role="alert">{runtime.error}</p>}
            <button className="secondary-button" onClick={runtime.demo}>
              Посмотреть демонстрацию
            </button>
          </>
        )}
      </section>
    </div>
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
