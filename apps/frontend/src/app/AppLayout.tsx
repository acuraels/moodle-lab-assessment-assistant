import { useEffect } from "react";
import { matchPath, Outlet, useLocation } from "react-router";
import { Sidebar } from "../components/layout/Sidebar";
import { MobileHeader } from "../components/layout/MobileHeader";
import { Icon } from "../components/ui/Icon";
import { HelpModal } from "../components/ui/HelpModal";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { useDemoSession } from "./useDemoSession";
import { useRuntime } from "./runtime";
import { RequestState } from "../components/ui/RequestState";

export function AppLayout() {
  const { pathname } = useLocation();
  const path = pathname.replace(/\/+$/, "") || "/";
  const mobile = useMediaQuery("(max-width: 767px)");
  const { help, setHelp, notice, dismiss, lab, labResource } = useDemoSession();
  const { mode, leave, user } = useRuntime();
  const settings = path === "/teacher/settings";
  const student = mode === "demo" ? path.startsWith("/student/") : user?.role === "student";
  const known =
    settings ||
    student ||
    path === "/teacher" ||
    !!matchPath("/teacher/submissions/:id", path);
  useEffect(() => {
    const closeHelp = () => setHelp(false);
    window.addEventListener("popstate", closeHelp);
    return () => window.removeEventListener("popstate", closeHelp);
  }, [setHelp]);
  return (
    <div className="app">
      {!student && <Sidebar />}
      {!student && mobile && <MobileHeader />}
      <div className={student ? "student-shell" : "main-shell"}>
        <main>
          {mode === "demo" && (
            <div className="demo-notice">
              <strong>Демонстрационная версия</strong>
              <span>Тестовые данные · Без подключения к Moodle</span>
              <button className="mode-switch" onClick={leave}>Выйти из демо</button>
            </div>
          )}
          {known && (
            <div className="page-heading">
              <div>
                <div className="eyebrow">
                  <span /> {lab.name.toUpperCase()}
                </div>
                <h1>
                  {settings
                    ? "Настройки ИИ-ассистента"
                    : student
                      ? "Моя лабораторная работа"
                      : "Обзор работ"}
                </h1>
                {settings && <p>Материалы и критерии проверки лабораторной.</p>}
              </div>
            </div>
          )}
          {mode === "api" && (
            <RequestState error={labResource.error} retry={labResource.retry} />
          )}
          <Outlet />
          <footer className="page-footer">
            {student && (
              <>
                {user?.name && <span>{user.name}</span>}
                <button className="mode-switch" onClick={() => setHelp(true)}>
                  Как пользоваться
                </button>
              </>
            )}
            {mode === "api" && (
              <button className="mode-switch" onClick={leave}>Завершить сессию</button>
            )}
          </footer>
        </main>
      </div>
      {notice && (
        <div className="toast" role="status">
          <Icon name="check" size={18} />
          {notice}
          <button onClick={dismiss} aria-label="Закрыть уведомление">
            ×
          </button>
        </div>
      )}
      {help && <HelpModal onClose={() => setHelp(false)} />}
    </div>
  );
}
