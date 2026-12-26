"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useAuth } from "@/components/auth";
import { post, type User } from "@/lib/api";

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const router = useRouter();
  const { setUser } = useAuth();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const signup = mode === "signup";

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const user = await post<User>(
        signup ? "/api/auth/signup" : "/api/auth/login",
        signup ? { name, email, password } : { email, password },
      );
      setUser(user);
      router.push("/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
      setBusy(false);
    }
  }

  return (
    <div className="auth-wrap">
      <div className="panel auth">
        <h1>{signup ? "Create your account" : "Welcome back"}</h1>
        <p className="muted" style={{ margin: "0 0 24px" }}>
          {signup
            ? "Free. You get a few voice negotiations a day."
            : "Log in to start a negotiation or review past calls."}
        </p>
        <form className="form" onSubmit={submit}>
          {signup && (
            <div className="field">
              <label htmlFor="name">Name</label>
              <input id="name" className="input" value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} autoComplete="name" />
            </div>
          )}
          <div className="field">
            <label htmlFor="email">Email</label>
            <input id="email" className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              id="password"
              className="input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              minLength={signup ? 8 : 1}
              autoComplete={signup ? "new-password" : "current-password"}
            />
            {signup && <span className="note">At least 8 characters.</span>}
          </div>
          {error && <div className="error">{error}</div>}
          <button className="pill dark lg" type="submit" disabled={busy}>
            {busy ? <span className="spinner" /> : signup ? "Sign up" : "Log in"}
          </button>
        </form>
        <p className="muted" style={{ margin: "20px 0 0", fontSize: 14 }}>
          {signup ? (
            <>Already have an account? <Link href="/login" style={{ textDecoration: "underline" }}>Log in</Link></>
          ) : (
            <>New here? <Link href="/signup" style={{ textDecoration: "underline" }}>Create an account</Link></>
          )}
        </p>
      </div>
    </div>
  );
}
