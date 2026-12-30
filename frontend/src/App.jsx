import { useState, useEffect, useCallback } from "react";
import Chat from "./components/ChatInterface";
import Library from "./components/DocumentUpload";

import Admin from "./components/Admin";
const initialInvite = new URLSearchParams(location.hash.slice(1)).get("invite");
if (initialInvite) history.replaceState(null, "", location.pathname);

export default function App() {
  const [invite, setInvite] = useState(initialInvite);
  const [monitor, showMonitor] = useState(false);
  const [session, setSession] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const expire = useCallback(() => {
    showMonitor(false);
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
      const credentials = Object.fromEntries(new FormData(e.currentTarget));
      showMonitor(false);
      if (invite) {
        await api("register/", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...credentials, invite }),
        });
        setInvite(null);
      }
      setSession(
        await api("login/", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(credentials),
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
          <h1>{invite ? "Join Folio" : "Sign in"}</h1>
          {invite && (
            <p>
              Choose a username of 3–64 letters, digits, dots, underscores or
              hyphens and a password of 16–128 characters.
            </p>
          )}
          <p>Search and ask questions about your private documents.</p>
          <label>
            Username
            <input
              required
              pattern={invite ? "[a-zA-Z0-9_.\\-]{3,64}" : undefined}
              name="username"
              autoComplete="username"
            />
          </label>
          <label>
            Password
            <input
              required
              name="password"
              type="password"
              minLength={invite ? 16 : undefined}
              maxLength={invite ? 128 : undefined}
              autoComplete={invite ? "new-password" : "current-password"}
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <button disabled={busy}>
            {busy
              ? "Please wait…"
              : invite
                ? "Create account"
                : "Open workspace →"}
          </button>
          {invite && (
            <button
              type="button"
              className="quiet"
              onClick={() => {
                setInvite(null);
                setError("");
              }}
            >
              Back to sign in
            </button>
          )}
        </form>
      </main>
    );
  return (
    <>
      <header>
        <strong>◩ &nbsp; Folio</strong>
        {session.admin && (
          <button className="quiet" onClick={() => showMonitor(!monitor)}>
            {monitor ? "Workspace" : "Admin"}
          </button>
        )}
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
      {monitor && session.admin && <Admin api={api} />}
      <main hidden={monitor} className="workspace">
        <Library api={api} />
        <Chat admin={session.admin} api={api} />
      </main>
    </>
  );
}
