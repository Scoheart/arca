import { KeyRound } from "lucide-react";
import { useEffect, useRef, useState, type Ref, type SubmitEvent } from "react";
import { encryptedKeyName, minimumPassphraseLength, openKey, sealKey } from "./keyVault";

type Action = "save" | "unlock";

function storedKey(name?: string) {
  try { return name ? localStorage.getItem(name) : null; }
  catch { return null; }
}

export function ProviderKey({ scope, value, change, inputRef }: {
  scope?: string;
  value: string;
  change(value: string): void;
  inputRef: Ref<HTMLInputElement>;
}) {
  const name = scope && encryptedKeyName(scope);
  const [record, setRecord] = useState(() => storedKey(name));
  const [action, setAction] = useState<Action>();
  const [passphrase, setPassphrase] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = useRef<AbortController | null>(null);
  const available = !!(name && globalThis.crypto?.subtle);
  const entered = !!value.trim();

  useEffect(() => {
    function onStorage(event: StorageEvent) {
      if (event.key === name || event.key === null) setRecord(storedKey(name));
    }
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("storage", onStorage);
      active.current?.abort();
    };
  }, [name]);

  function show(next?: Action) {
    setAction(next);
    setPassphrase("");
    setError("");
  }

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!scope || !name || !action || !passphrase || active.current) return;
    if (action === "save" && (!entered || passphrase.length < minimumPassphraseLength || !passphrase.trim())) return;
    const operation = new AbortController();
    active.current = operation;
    setBusy(true);
    setError("");
    try {
      if (action === "save") {
        const encrypted = await sealKey(scope, value.trim(), passphrase);
        if (operation.signal.aborted) return;
        localStorage.setItem(name, encrypted);
        setRecord(encrypted);
      } else {
        if (!record) throw new Error("No saved key.");
        const key = await openKey(scope, record, passphrase);
        if (operation.signal.aborted) return;
        if (localStorage.getItem(name) !== record) throw new Error("The saved key changed.");
        change(key);
      }
      show();
    } catch {
      if (!operation.signal.aborted) {
        setPassphrase("");
        setError(action === "save" ? "Could not save the encrypted key in this browser." :
          "Could not unlock the saved key. Check the passphrase.");
      }
    } finally {
      active.current = null;
      if (!operation.signal.aborted) setBusy(false);
    }
  }

  function forget() {
    if (!name) return;
    try {
      localStorage.removeItem(name);
      change("");
      setRecord(null);
      show();
    } catch { setError("Could not remove the saved key."); }
  }

  return <>
    <label className="field">
      <span>API key</span>
      <div className="input-icon"><KeyRound size={14} />
        <input ref={inputRef} type="password" aria-label="API key" value={value} onChange={(event) => change(event.target.value)}
          placeholder={record ? "Enter or unlock API key" : "Enter API key"} autoComplete="current-password"
          spellCheck={false} disabled={busy} />
      </div>
      <small>Used in this tab. {available && "You can save an encrypted copy in this browser."}</small>
    </label>
    {available && (entered || record || action) && <div className="key-vault">
      {record && <p className="key-vault-status">{entered ? "Encrypted copy saved" : "Saved key is locked"}</p>}
      {action ? <form className="key-vault-form" onSubmit={submit}>
        <label className="field">
          <span>Encryption passphrase</span>
          <input type="password" required minLength={action === "save" ? minimumPassphraseLength : undefined}
            autoComplete={action === "save" ? "new-password" : "current-password"} value={passphrase}
            maxLength={512} disabled={busy} onChange={(event) => setPassphrase(event.target.value)} />
          {action === "save" && <small>Use at least {minimumPassphraseLength} characters.</small>}
        </label>
        <div className="key-vault-actions">
          <button type="submit" className="button outlined" disabled={busy || !passphrase}>
            {action === "save" ? "Encrypt and save" : "Unlock key"}
          </button>
          <button type="button" className="button quiet" disabled={busy} onClick={() => show()}>Cancel</button>
        </div>
      </form> : <div className="key-vault-actions">
        {entered && <button type="button" className="button outlined" onClick={() => show("save")}>
          {record ? "Replace encrypted copy" : "Save encrypted key"}
        </button>}
        {record && (entered
          ? <button type="button" className="button quiet" onClick={() => { change(""); show(); }}>Lock key</button>
          : <button type="button" className="button outlined" onClick={() => show("unlock")}>Unlock saved key</button>)}
        {record && <button type="button" className="button quiet" onClick={forget}>Forget saved key</button>}
      </div>}
      {error && <p className="error-text" role="status">{error}</p>}
    </div>}
  </>;
}
