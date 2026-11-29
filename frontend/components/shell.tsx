import Link from "next/link";
import type { ReactNode } from "react";

export function BridgeMark() {
  return (
    <svg
      width="30"
      height="30"
      viewBox="0 0 30 30"
      fill="none"
      aria-hidden="true"
    >
      <rect width="30" height="30" rx="8" fill="currentColor" />
      <path
        d="M7 20V10m16 10V10M7 15c5 0 5-5 8-5s3 5 8 5M7 19c5 0 5-5 8-5s3 5 8 5"
        stroke="white"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}
export function Shell({
  children,
  workspace = false,
}: {
  children: ReactNode;
  workspace?: boolean;
}) {
  return (
    <div className="app-shell">
      <a href="#main" className="skip-link">
        Skip to workspace
      </a>
      <aside className="sidebar">
        <Link href="/" className="brand">
          <BridgeMark />
          <span>
            SupportBridge
            <span className="brand-sub">ENGINEERING INTELLIGENCE</span>
          </span>
        </Link>
        <div className="nav-label">WORKSPACE</div>
        <nav aria-label="Main navigation">
          <Link
            href="/"
            className={!workspace ? "nav-item selected" : "nav-item"}
          >
            <span aria-hidden="true">▦</span> Investigations
          </Link>
          {workspace && (
            <a className="nav-item selected" href="#main">
              <span aria-hidden="true">↳</span> Current investigation
            </a>
          )}
        </nav>
        <div className="sidebar-bottom">
          <span className="demo-label">
            <span className="dot" /> Synthetic environment
          </span>
          <p>
            Real tools. Recorded evidence.
            <br />
            Human decisions.
          </p>
          <div className="workspace-person">
            <span className="avatar">SB</span>
            <div>
              Demo workspace<small>Anonymous, session-scoped</small>
            </div>
          </div>
        </div>
      </aside>
      <div className="app-content">
        <header className="topbar">
          <span>
            Workspace <span className="slash">/</span>{" "}
            <strong>{workspace ? "Investigation" : "Investigations"}</strong>
          </span>
          <span className="topbar-note">
            Read-only investigation{" "}
            <span className="shield" aria-hidden="true">
              ◇
            </span>
          </span>
        </header>
        {children}
        <footer className="app-footer">
          SupportBridge · Synthetic checkout and customer incidents. No real
          payments or external issue writes.
        </footer>
      </div>
    </div>
  );
}
