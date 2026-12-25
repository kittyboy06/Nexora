import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type { CalendarEvent, NoteEntry } from "../types";

export function NotesView() {
  const [notes, setNotes] = useState<NoteEntry[]>([]);
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [tags, setTags] = useState("");
  const [eventTitle, setEventTitle] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    api.listNotes().then(setNotes).catch((e) => setError(String(e)));
    api.listCalendarEvents().then(setEvents).catch((e) => setError(String(e)));
  };

  useEffect(() => {
    load();
  }, []);

  const handleCreateNote = async () => {
    if (!title.trim()) return;
    setError(null);
    try {
      await api.createNote(title.trim(), body, tags.trim());
      setTitle("");
      setBody("");
      setTags("");
      load();
    } catch (e) {
      setError(String(e));
    }
  };

  const handleAddReminder = async () => {
    if (!eventTitle.trim()) return;
    setError(null);
    try {
      const due = Math.floor(Date.now() / 1000) + 3600;
      await api.addCalendarEvent(eventTitle.trim(), due);
      setEventTitle("");
      load();
    } catch (e) {
      setError(String(e));
    }
  };

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", alignContent: "start" }}>
      <h2 style={{ margin: 0 }}>Notes & Calendar</h2>
      {error && <div style={{ color: "var(--danger)", fontSize: "13px" }}>{error}</div>}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem" }}>
        <section className="neo-card" style={{ display: "grid", gap: "10px", alignContent: "start" }}>
          <strong>New Note</strong>
          <input className="input" placeholder="Note title" value={title} onChange={(e) => setTitle(e.target.value)} />
          <textarea className="textarea" rows={4} placeholder="Markdown content..." value={body} onChange={(e) => setBody(e.target.value)} />
          <div style={{ display: "flex", gap: "8px" }}>
            <input className="input" placeholder="Tags (comma-separated)" value={tags} onChange={(e) => setTags(e.target.value)} />
            <button className="btn highlight" onClick={() => void handleCreateNote()}>Save</button>
          </div>
          {notes.map((n) => (
            <div key={n.id} style={{ borderTop: "1px solid var(--border)", paddingTop: "8px", display: "grid", gap: "4px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong>{n.title}</strong>
                <button className="btn danger" style={{ padding: "2px 8px", fontSize: "11px" }} onClick={() => void api.deleteNote(n.id).then(load)}>
                  Delete
                </button>
              </div>
              <div style={{ fontSize: "12.5px", whiteSpace: "pre-wrap" }}>{n.body_md}</div>
              {n.tags && <div style={{ fontSize: "11px", color: "var(--muted)" }}>#{n.tags}</div>}
            </div>
          ))}
        </section>

        <section className="neo-card" style={{ display: "grid", gap: "10px", alignContent: "start" }}>
          <strong>Reminders & Calendar</strong>
          <div style={{ display: "flex", gap: "8px" }}>
            <input className="input" placeholder="New reminder (in 1h)..." value={eventTitle} onChange={(e) => setEventTitle(e.target.value)} />
            <button className="btn highlight" onClick={() => void handleAddReminder()}>Add</button>
          </div>
          {events.map((ev) => (
            <label key={ev.id} style={{ display: "flex", alignItems: "center", gap: "8px", cursor: "pointer", fontSize: "13px" }}>
              <input
                type="checkbox"
                checked={ev.completed}
                onChange={() => void api.toggleCalendarEvent(ev.id).then(load)}
              />
              <span style={{ textDecoration: ev.completed ? "line-through" : "none" }}>{ev.title}</span>
              <span style={{ marginLeft: "auto", fontSize: "11px", color: "var(--muted)" }}>
                {new Date(ev.due_epoch * 1000).toLocaleString()}
              </span>
            </label>
          ))}
        </section>
      </div>
    </div>
  );
}
