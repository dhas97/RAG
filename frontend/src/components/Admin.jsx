import { useState, useEffect } from "react";

export default function Admin({ api }) {
  const [data, setData] = useState(null),
    [links, setLinks] = useState([]),
    [fresh, setFresh] = useState(null),
    [busy, setBusy] = useState(true),
    [message, setMessage] = useState("");
  async function refresh(action) {
    setBusy(true);
    setMessage("");
    try {
      if (action) await action();
      const [stats, list] = await Promise.all([
        api("admin/dashboard/"),
        api("admin/invites/"),
      ]);
      setData(stats);
      setLinks(list);
      setFresh((old) => (list.some((i) => i.id === old?.id) ? old : null));
    } catch (e) {
      setMessage(e.message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    refresh();
  }, []);
  const url = fresh ? location.origin + "/#invite=" + fresh.token : "";
  return (
    <main className="admin">
      <div className="row">
        <h1>Admin</h1>
        <button disabled={busy} onClick={() => refresh()}>
          Refresh
        </button>
      </div>
      {message && <p role="status">{message}</p>}
      <article>
        <div className="row">
          <h2>Invitations</h2>
          <button
            disabled={busy}
            onClick={() =>
              refresh(async () =>
                setFresh(await api("admin/invites/", { method: "POST" })),
              )
            }
          >
            Create invite
          </button>
        </div>
        <p>Send the link privately. It works once and expires in 24 hours.</p>
        {fresh && (
          <>
            <label>
              Invite link #{fresh.id}
              <input readOnly value={url} onFocus={(e) => e.target.select()} />
            </label>
            <button
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(url);
                  setMessage("Link copied.");
                } catch {
                  setMessage("Select and copy the link manually.");
                }
              }}
            >
              Copy link
            </button>
          </>
        )}
        {links.map((i) => (
          <p className="row" key={i.id}>
            #{i.id} · Expires {new Date(i.expires).toLocaleString()}
            <button
              disabled={busy}
              className="quiet"
              onClick={() =>
                refresh(async () => {
                  await api("admin/invites/" + i.id + "/", {
                    method: "DELETE",
                  });
                  if (i.id === fresh?.id) setFresh(null);
                })
              }
            >
              Revoke
            </button>
          </p>
        ))}
      </article>
      {data && (
        <>
          <article>
            <h2>Activity · Last 24 hours</h2>
            <div className="stats">
              {Object.entries({
                "Metered requests": data.requests,
                "HTTP errors": data.errors,
                "Mean latency":
                  data.mean_ms == null ? "—" : data.mean_ms + " ms",
                "Chat cache hits": data.hits + " / " + data.chats,
              }).map(([label, value]) => (
                <div key={label}>
                  {label}
                  <br />
                  <strong>{value}</strong>
                </div>
              ))}
            </div>
            {Object.entries(data.providers).map(([model, p]) => (
              <p key={model}>
                <b>{model}</b>
                <br />
                {p.calls} attempts · {p.failures} failed · {p.limited} limited ·{" "}
                {p.tokens} tokens · ${p.usd.toFixed(5)} estimated
              </p>
            ))}
          </article>
          <article>
            <h2>Answer evaluations · Last 24 hours</h2>
            {data.judged ? (
              <>
                <p>{data.judged} model-judged answers. Scores are estimates.</p>
                {Object.entries(data.scores).map(([key, n]) => (
                  <p key={key} className="row">
                    {key}
                    <meter aria-label={key} value={n} max={data.judged} />
                    {Math.round((100 * n) / data.judged)}%
                  </p>
                ))}
              </>
            ) : (
              <p>
                No completed evaluations. Select “Evaluate this answer” before
                asking a question, then refresh here once the job finishes.
              </p>
            )}
          </article>
          <article>
            <h2>Background jobs</h2>
            <p>Oldest queue delay · {data.lag}s</p>
            {Object.entries(data.jobs).map(([state, n]) => (
              <span key={state}>
                {state} · {n} &nbsp;{" "}
              </span>
            ))}
          </article>
        </>
      )}
    </main>
  );
}
