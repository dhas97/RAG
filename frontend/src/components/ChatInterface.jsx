import { useState, useEffect, useRef } from "react";
import Message from "./MessageBubble";
export default function Chat({ api, admin }) {
  const [evaluate, setEvaluate] = useState(false);
  const [history, setHistory] = useState([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const bottom = useRef();
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "nearest" });
  }, [history, busy]);
  async function ask(e) {
    e.preventDefault();
    if (!question.trim() || busy) return;
    setError("");
    setBusy(true);
    try {
      const result = await api("chat/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          evaluate,
          use_query_transform: false,
        }),
      });
      setEvaluate(false);
      setHistory((h) => [...h.slice(-19), { ...result, question }]);
      setQuestion("");
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section aria-label="Chat">
      <div className="scroll" role="log">
        {!history.length && (
          <div className="empty">
            <small>DOCUMENT CHAT</small>
            <h1>What would you like to find?</h1>
            <p>
              Add a document and wait until it’s ready. Ask a specific question,
              then expand a source to check the evidence.
            </p>
          </div>
        )}
        {history.map((m, i) => (
          <Message key={i} message={m} />
        ))}
        {busy && <p>Searching your documents…</p>}
        <div ref={bottom} />
      </div>
      {error && <p role="alert">{error} Your question is saved below.</p>}
      <form onSubmit={ask}>
        {admin && (
          <label className="evaluate">
            <input
              type="checkbox"
              checked={evaluate}
              disabled={busy}
              onChange={(e) => setEvaluate(e.target.checked)}
            />{" "}
            Evaluate this answer (extra Gemini call)
          </label>
        )}
        <label htmlFor="question">Ask a question</label>
        <textarea
          id="question"
          rows="3"
          maxLength="2000"
          placeholder="When is the next deadline?"
          value={question}
          disabled={busy}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing)
              ask(e);
          }}
        />
        <div className="row">
          <small>Each question stands alone.</small>
          <button disabled={busy || !question.trim()}>Ask ↑</button>
        </div>
      </form>
    </section>
  );
}
