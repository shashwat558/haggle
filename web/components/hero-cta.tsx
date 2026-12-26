"use client";

import Link from "next/link";
import { useAuth } from "@/components/auth";

export function HeroCta() {
  const { user } = useAuth();
  return (
    <div className="row-gap">
      {user ? (
        <Link className="pill dark lg" href="/dashboard">Start a negotiation</Link>
      ) : (
        <>
          <Link className="pill dark lg" href="/signup">Sign up and talk to it</Link>
          <Link className="pill lg" href="/login">Log in</Link>
        </>
      )}
    </div>
  );
}
