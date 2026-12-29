import { useState, useEffect, useCallback } from "react";
export default function Library({ api }) {
  const [docs, setDocs] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => {
    try {
      setDocs(await api("documents/"));
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }, [api]);
  useEffect(() => {
    refresh();
  }, [refresh]);
  useEffect(() => {
    if (
      error ||
      !docs?.some((d) => ["pending", "processing"].includes(d.status))
    )
      return;
    const timer = setTimeout(refresh, 3000);
    return () => clearTimeout(timer);
  }, [docs, error, refresh]);
  async function update(path, opts) {
    setBusy(true);
    try {
      await api("documents/" + path, opts);
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <aside>
      <h2>Library</h2>
      <label>
        Add PDF or TXT · 10 MiB max
        <input
          type="file"
          accept=".pdf,.txt"
          disabled={busy}
          onChange={(e) => {
            const file = e.target.files[0];
            if (!file) return;
            const body = new FormData();
            body.append("file", file);
            e.target.value = "";
            update("upload/", { method: "POST", body });
          }}
        />
      </label>
      {error && (
        <p role="alert">
          {error}{" "}
          <button className="quiet" onClick={refresh}>
            Refresh
          </button>
        </p>
      )}
      <div aria-live="polite">
        {busy
          ? "Updating…"
          : !docs
            ? "Loading…"
            : !docs.length
              ? "No documents yet."
              : null}
      </div>
      {docs?.map((d) => (
        <article key={d.id}>
          <b>{d.name}</b>
          <div className="row">
            <small role="status">
              {d.status === "done"
                ? "Ready · " + d.chunk_count + " passages"
                : d.status}
            </small>
            <button
              className="quiet"
              disabled={busy}
              aria-label={"Delete " + d.name}
              onClick={() => {
                if (confirm("Delete " + d.name + " and all its passages?"))
                  update(d.id + "/", { method: "DELETE" });
              }}
            >
              Delete
            </button>
          </div>
          {d.status === "processing" && (
            <progress
              aria-label={"Processing " + d.name}
              value={d.chunks_done}
              max={d.chunks_total || 1}
            />
          )}
          {d.error_message && <p role="alert">{d.error_message}</p>}
        </article>
      ))}
    </aside>
  );
}
