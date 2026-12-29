import { useState, useEffect, useCallback } from "react";
import Chat from "./components/ChatInterface";
import Library from "./components/DocumentUpload";

export default function App() {
  const [session, setSession] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const expire = useCallback(() => {
    setSession(null);
    setError("Session expired. Sign in again.");
  }, []);
  useEffect(() => {
    if (!session) return;
    const timer = setTimeout(
      expire,
      Math.max(0, Date.parse(session.expires) - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [session, expire]);
  const api = useCallback(
    async (path, options = {}) => {
      const headers = new Headers(options.headers);
      if (session) headers.set("Authorization", "Bearer " + session.token);
      const res = await fetch("/api/" + path, {
        ...options,
        headers,
        signal: AbortSignal.timeout(100000),
      });
      if (res.status === 401 && session) expire();
      if (res.status === 204) return;
      const data = await res.json().catch(() => ({}));
      if (!res.ok)
        throw Error(
          (data.error || "Request failed. Please retry.") +
            (data.retry_after ? " Wait " + data.retry_after + "s." : ""),
        );
      return data;
    },
    [session, expire],
  );
  async function login(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      setSession(
        await api("login/", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(
            Object.fromEntries(new FormData(e.currentTarget)),
          ),
        }),
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  if (!session)
    return (
      <main className="login">
        <form onSubmit={login}>
          <strong>◩ &nbsp; Folio</strong>
          <h1>Sign in</h1>
          <p>Search and ask questions about your private documents.</p>
          <label>
            Username
            <input required name="username" autoComplete="username" />
          </label>
          <label>
            Password
            <input
              required
              name="password"
              type="password"
              autoComplete="current-password"
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <button disabled={busy}>
            {busy ? "Signing in…" : "Open workspace →"}
          </button>
        </form>
      </main>
    );
  return (
    <>
      <header>
        <strong>◩ &nbsp; Folio</strong>
        <button
          className="quiet"
          onClick={async () => {
            try {
              await api("logout/", { method: "POST" });
              setSession(null);
              setError("");
            } catch (e) {
              setError("Sign out failed. Please retry.");
            }
          }}
        >
          Sign out
        </button>
      </header>
      {error && <p role="alert">{error}</p>}
      <main className="workspace">
        <Library api={api} />
        <Chat api={api} />
      </main>
    </>
  );
}
