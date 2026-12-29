export default function Message({ message }) {
  return (
    <article>
      <h3>{message.question}</h3>
      <p>{message.answer}</p>
      {message.citations.map((c) => (
        <details key={c.index}>
          <summary>
            [{c.index}] {c.document_name}
            {c.page_number ? " · Page " + c.page_number : ""}
          </summary>
          <blockquote>{c.excerpt}</blockquote>
        </details>
      ))}
    </article>
  );
}
