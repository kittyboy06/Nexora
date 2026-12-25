import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type { EmailMessage } from "../types";

export function InboxView() {
  const [configured, setConfigured] = useState(false);
  const [messages, setMessages] = useState<EmailMessage[]>([]);
  const [imapHost, setImapHost] = useState("imap.gmail.com");
  const [smtpHost, setSmtpHost] = useState("smtp.gmail.com");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [to, setTo] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [status, setStatus] = useState<string | null>(null);

  const load = () => {
    api.hasEmailConfig().then(setConfigured).catch(() => {});
    api.listEmailMessages().then(setMessages).catch(() => {});
  };

  useEffect(() => {
    load();
  }, []);

  const handleSaveConfig = async () => {
    setStatus(null);
    try {
      await api.saveEmailConfig({
        imap_host: imapHost,
        imap_port: 993,
        smtp_host: smtpHost,
        smtp_port: 465,
        username,
        password,
      });
      setConfigured(true);
      setPassword("");
      setStatus("Email credentials saved in EncryptedFileVault.");
    } catch (e) {
      setStatus(String(e));
    }
  };

  const handleSend = async () => {
    if (!to.trim() || !subject.trim()) return;
    setStatus(null);
    try {
      const res = await api.sendEmailSmtp(to.trim(), subject.trim(), body);
      setStatus(res);
      setTo("");
      setSubject("");
      setBody("");
    } catch (e) {
      setStatus(String(e));
    }
  };

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", alignContent: "start" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 style={{ margin: 0 }}>Email Inbox (Vault-Backed)</h2>
        <span className="status-pill">{configured ? "Configured" : "Not Configured"}</span>
      </div>

      {status && <div style={{ fontSize: "12.5px", fontFamily: "monospace" }}>{status}</div>}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem" }}>
        <section className="neo-card" style={{ display: "grid", gap: "8px", alignContent: "start" }}>
          <strong>Compose / Send (SMTP TLS)</strong>
          <input className="input" placeholder="To" value={to} onChange={(e) => setTo(e.target.value)} />
          <input className="input" placeholder="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} />
          <textarea className="textarea" rows={5} placeholder="Message body..." value={body} onChange={(e) => setBody(e.target.value)} />
          <button className="btn highlight" onClick={() => void handleSend()}>Send Email</button>
        </section>

        <section className="neo-card" style={{ display: "grid", gap: "8px", alignContent: "start" }}>
          <strong>IMAP / SMTP Vault Configuration</strong>
          <input className="input" placeholder="IMAP host" value={imapHost} onChange={(e) => setImapHost(e.target.value)} />
          <input className="input" placeholder="SMTP host" value={smtpHost} onChange={(e) => setSmtpHost(e.target.value)} />
          <input className="input" placeholder="Email / Username" value={username} onChange={(e) => setUsername(e.target.value)} />
          <input className="input" type="password" placeholder="App Password (stored in Vault)" value={password} onChange={(e) => setPassword(e.target.value)} />
          <button className="btn secondary" onClick={() => void handleSaveConfig()}>Save to Vault</button>
        </section>
      </div>

      <section className="neo-card" style={{ display: "grid", gap: "8px" }}>
        <strong>Cached Inbox ({messages.length})</strong>
        {messages.length === 0 ? (
          <div style={{ fontSize: "13px", color: "var(--muted)" }}>No cached messages yet.</div>
        ) : (
          messages.map((m) => (
            <div key={m.id} style={{ borderTop: "1px solid var(--border)", paddingTop: "8px" }}>
              <div><strong>{m.subject}</strong> · <span style={{ fontSize: "12px", color: "var(--muted)" }}>{m.sender}</span></div>
              <div style={{ fontSize: "12.5px" }}>{m.body_text}</div>
            </div>
          ))
        )}
      </section>
    </div>
  );
}
