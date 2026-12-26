"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useAuth } from "@/components/auth";

export function Nav() {
  const { user, loading, logout } = useAuth();
  const path = usePathname();
  const router = useRouter();
  const on = (p: string) => (path === p || path.startsWith(p + "/") ? "on" : "");

  return (
    <nav className="top">
      <div className="col">
        <Link className="brand" href="/">
          <span className="dot" />
          haggle
        </Link>
        <div className="links">
          <Link href="/#how" className={path === "/" ? "" : ""}>How it works</Link>
          <Link href="/#guarantees">Guarantees</Link>
          {user && (
            <Link href="/dashboard" className={on("/dashboard")}>Dashboard</Link>
          )}
          <a href="https://github.com/shashwat558/haggle">GitHub</a>
        </div>
        <div className="nav-right">
          {loading ? null : user ? (
            <>
              <span className="who">{user.name}</span>
              <Link className="pill dark" href="/dashboard">New negotiation</Link>
              <button
                className="pill"
                onClick={async () => {
                  await logout();
                  router.push("/");
                }}
              >
                Log out
              </button>
            </>
          ) : (
            <>
              <Link className="pill" href="/login">Log in</Link>
              <Link className="pill dark" href="/signup">Sign up</Link>
            </>
          )}
        </div>
      </div>
    </nav>
  );
}
