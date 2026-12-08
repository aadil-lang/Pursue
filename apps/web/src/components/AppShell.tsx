"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";
import { useWorkspace } from "@/components/WorkspaceProvider";

interface NavItem {
  href: string;
  label: string;
  description: string;
  badge?: string | null;
}

export interface AppShellProps {
  title: string;
  subtitle: string;
  breadcrumb?: string;
  actions?: ReactNode;
  children: ReactNode;
}

export function AppShell({
  title,
  subtitle,
  breadcrumb = "Workspace",
  actions,
  children,
}: AppShellProps) {
  const pathname = usePathname();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const {
    isHostedMode,
    authRequired,
    hostedSession,
    profileRecord,
    signOutHosted,
    switchTenant,
  } = useWorkspace();

  const conflictCount =
    profileRecord?.traceability.filter((t) => t.has_conflicts).length ?? 0;
  const unverifiedCount =
    profileRecord?.traceability.reduce((sum, t) => sum + t.unverified_count, 0) ?? 0;
  const profileAlertBadge =
    conflictCount > 0
      ? `${conflictCount} conflict`
      : unverifiedCount > 0
        ? `${unverifiedCount} review`
        : null;

  const navItems: NavItem[] = [
    {
      href: "/dashboard",
      label: "Command Center",
      description: "Priorities, queue & readiness",
    },
    {
      href: "/profile",
      label: "Profile & Evidence",
      description: "12 sections, resume & provenance",
      badge: profileAlertBadge,
    },
    {
      href: "/opportunities",
      label: "Opportunities",
      description: "Discovery, employers & queue",
    },
    {
      href: "/applications",
      label: "Applications",
      description: "Tailoring, review & export",
    },
    {
      href: "/interviews",
      label: "Interviews",
      description: "Study plans & mock sessions",
    },
    {
      href: "/settings",
      label: "Settings & Privacy",
      description: "Auth, AI & backend health",
    },
  ];

  const modeBadge = authRequired
    ? { cls: "badge--warn", label: isHostedMode ? "Signed Out" : "Locked" }
    : isHostedMode
      ? { cls: "badge--ok", label: "Hosted Session" }
      : { cls: "badge--ok", label: "Local Encrypted" };

  return (
    <div className="app-shell">
      {/* Mobile compact header */}
      <header className="mobile-topbar">
        <Link href="/dashboard" className="brand-link">
          <span className="brand-mark">P</span>
          <span>PURSUE</span>
        </Link>
        <div className="mobile-topbar__right">
          <span className={`badge ${modeBadge.cls}`}>{modeBadge.label}</span>
          <button
            type="button"
            className="button button--secondary button--sm"
            aria-expanded={mobileMenuOpen}
            aria-controls="pursue-sidebar-nav"
            onClick={() => setMobileMenuOpen((open) => !open)}
          >
            {mobileMenuOpen ? "Close" : "Menu"}
          </button>
        </div>
      </header>

      {/* Persistent desktop sidebar / responsive mobile nav */}
      <aside
        id="pursue-sidebar-nav"
        className={`sidebar ${mobileMenuOpen ? "sidebar--open" : ""}`}
        aria-label="Primary navigation"
      >
        <div className="sidebar__brand">
          <Link
            href="/dashboard"
            className="brand-link"
            onClick={() => setMobileMenuOpen(false)}
          >
            <span className="brand-mark">P</span>
            <div>
              <div className="brand-name">PURSUE</div>
              <div className="brand-sub">Career Intelligence</div>
            </div>
          </Link>
          <span className={`badge ${modeBadge.cls}`}>{modeBadge.label}</span>
        </div>

        <nav className="sidebar__nav" aria-label="Workspace routes">
          {navItems.map((item) => {
            const active =
              pathname === item.href ||
              (pathname === "/" && item.href === "/dashboard");
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={`sidebar__link ${active ? "sidebar__link--active" : ""}`}
                onClick={() => setMobileMenuOpen(false)}
              >
                <div className="sidebar__link-row">
                  <span className="sidebar__link-title">{item.label}</span>
                  {item.badge && (
                    <span className="badge badge--warn">{item.badge}</span>
                  )}
                </div>
                <span className="sidebar__link-desc">{item.description}</span>
              </Link>
            );
          })}
        </nav>

        <div className="sidebar__footer">
          {isHostedMode && hostedSession?.authenticated && !authRequired && (
            <div className="sidebar__context">
              <div className="sidebar__context-label">Active Account</div>
              <div className="sidebar__context-value">
                {hostedSession.display_name ??
                  hostedSession.primary_email ??
                  hostedSession.user_id}
              </div>
              {hostedSession.memberships.length > 1 && (
                <select
                  aria-label="Workspace tenant switcher"
                  className="input input--sm"
                  value={hostedSession.tenant_id ?? ""}
                  onChange={(e) => {
                    const nextTenant = e.target.value;
                    if (nextTenant) void switchTenant(nextTenant);
                  }}
                >
                  {hostedSession.memberships.map((m) => (
                    <option key={m.tenant_id} value={m.tenant_id}>
                      {m.tenant_id} ({m.role})
                    </option>
                  ))}
                </select>
              )}
              <button
                type="button"
                className="button button--secondary button--sm"
                onClick={() => void signOutHosted()}
              >
                Sign Out
              </button>
            </div>
          )}

          {!authRequired && profileRecord && (
            <div className="sidebar__context">
              <div className="sidebar__context-label">Active Candidate</div>
              <div className="sidebar__context-value">
                {profileRecord.profile.identity.headline ??
                  profileRecord.profile.identity.current_title ??
                  "Candidate Profile"}
              </div>
              <div className="sidebar__context-meta">
                Version {profileRecord.current_version} &middot; Resume:{" "}
                {profileRecord.profile.has_resume ? "Linked" : "None"}
              </div>
            </div>
          )}

          {!authRequired && !profileRecord && (
            <div className="sidebar__context">
              <div className="sidebar__context-label">Candidate Profile</div>
              <div className="sidebar__context-meta">
                Not created yet &mdash; start in Profile &amp; Evidence.
              </div>
            </div>
          )}
        </div>
      </aside>

      {/* Main workspace column */}
      <main className="main-canvas">
        <header className="page-header">
          <div>
            <p className="breadcrumb" aria-label="Breadcrumb">
              PURSUE / <span>{breadcrumb}</span>
            </p>
            <h1 className="page-header__title">{title}</h1>
            <p className="page-header__subtitle">{subtitle}</p>
          </div>
          {actions && <div className="page-header__actions">{actions}</div>}
        </header>

        <div className="main-content">{children}</div>
      </main>
    </div>
  );
}
