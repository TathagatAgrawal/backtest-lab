// Preset detail: tutorial plus a read-only view of the spec, with a clone button.
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type Preset } from "../api";
import { ErrorBox, Markdown } from "../util";
import { useClonePreset } from "./Presets";

export default function PresetDetail() {
  const { id = "" } = useParams();
  const [preset, setPreset] = useState<Preset | null>(null);
  const [error, setError] = useState<unknown>(null);
  const { clone, busy, error: cloneError } = useClonePreset();

  useEffect(() => {
    api.preset(id).then(setPreset).catch(setError);
  }, [id]);

  if (error) return <ErrorBox error={error} />;
  if (!preset) return <div className="page">Loading…</div>;
  return (
    <div className="page">
      <Link to="/">← Starter strategies</Link>
      <div className="split">
        <div className="panel">
          <Markdown text={preset.tutorial ?? ""} />
          <button className="btn" disabled={busy !== null} onClick={() => clone(preset.id)}>
            {busy ? "Cloning…" : "Use this strategy"}
          </button>
          <ErrorBox error={cloneError} />
        </div>
        <div className="panel">
          <h4>Strategy spec (JSON)</h4>
          <p className="muted">
            The same JSON the builder edits and the API accepts. Coding agents can send it to{" "}
            <code>POST /api/v1/backtests</code>.
          </p>
          <pre className="json">{JSON.stringify(preset.spec, null, 2)}</pre>
        </div>
      </div>
    </div>
  );
}
