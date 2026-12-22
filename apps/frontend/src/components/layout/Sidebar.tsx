import { Link, NavLink, useLocation } from "react-router";
import { Icon } from "../ui/Icon";
import { useDemoSession } from "../../app/useDemoSession";
import { useRuntime } from "../../app/runtime";
import { initials } from "../../api/format";

export function Sidebar({
  variant = "desktop",
  onNavigate,
}: {
  variant?: "desktop" | "drawer";
  onNavigate?: () => void;
}) {
  const { pathname } = useLocation();
  const { students, setHelp, teacher } = useDemoSession();
  const { mode, user } = useRuntime();
  const demo = mode === "demo";
  const name = demo ? "Демо-профиль" : user?.name || "Пользователь";
  const drawer = variant === "drawer";
  const navClass = ({ isActive }: { isActive: boolean }) =>
    isActive ? "nav-item active" : "nav-item";
  return (
    <aside
      className={drawer ? "sidebar drawer-sidebar" : "sidebar desktop-sidebar"}
    >
      <Link
        className="brand"
        to="/teacher"
        onClick={onNavigate}
        aria-label="Лаб.АИ — главная"
      >
        <span className="brand-symbol">
          <Icon name="spark" size={25} />
        </span>
        лаб<span className="brand-ai">.ai</span>
      </Link>
      <div className="nav-label single-lab-nav-label">ЛАБОРАТОРНАЯ РАБОТА</div>
      <nav aria-label="Основная навигация">
        <NavLink
          to="/teacher"
          end={!pathname.startsWith("/teacher/submissions/")}
          className={navClass}
          aria-label="Обзор работ"
          title="Обзор работ"
          onClick={onNavigate}
        >
          <Icon name="grid" />
          Обзор работ
          <span className="nav-count">
            {demo
              ? students.length
              : (teacher.data?.stats.total_submitted ?? "—")}
          </span>
        </NavLink>
        <NavLink
          to="/teacher/settings"
          className={navClass}
          aria-label="Настройки ИИ"
          title="Настройки ИИ"
          onClick={onNavigate}
        >
          <Icon name="spark" />
          Настройки ИИ
          <span className="tiny-blue-dot" />
        </NavLink>
      </nav>
      <div className="sidebar-bottom">
        <button
          className="nav-item"
          aria-label="Как пользоваться"
          title="Как пользоваться"
          onClick={() => {
            onNavigate?.();
            setHelp(true);
          }}
        >
          <Icon name="help" />
          Как пользоваться
          <Icon name="arrow" size={15} />
        </button>
        <div
          className="profile"
          title={`${name} — Преподаватель`}
        >
          <span className="avatar profile-avatar" aria-label={name}>
            {initials(name)}
          </span>
          <div>
            <strong>{name}</strong>
            <small>Преподаватель</small>
          </div>
        </div>
      </div>
    </aside>
  );
}
