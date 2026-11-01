// Starter strategies gallery: browse presets and clone one into "My strategies".
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type Preset } from "../api";
import { ErrorBox } from "../util";

/** Clone a preset into the user's workspace and open it in the builder. */
export function useClonePreset() {
  const navigate = useNavigate();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const clone = async (id: string) => {
    setBusy(id);
    setError(null);
    try {
      const s = await api.createStrategy({ from_preset: id });
      navigate(`/strategies/${s.id}`);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };
  return { clone, busy, error };
}

export default function Presets() {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [error, setError] = useState<unknown>(null);
  const { clone, busy, error: cloneError } = useClonePreset();

  useEffect(() => {
    api.presets().then(setPresets).catch(setError);
  }, []);

  return (
    <div className="page">
      <h1>Starter strategies</h1>
      <p className="lead">
        Each starter strategy is also a short tutorial. Open one to read how it works, then clone it into your
        workspace to edit and backtest it.
      </p>
      <ErrorBox error={error || cloneError} />
      <div className="cards">
        {presets.map((p) => (
          <div className="card" key={p.id}>
            <div className="card-head">
              <h3>{p.name}</h3>
              <span className={`pill ${p.difficulty}`}>{p.difficulty}</span>
            </div>
            <p>{p.description}</p>
            <div className="tags">
              {p.tags
                .filter((t) => t !== "preset")
                .map((t) => (
                  <span className="tag" key={t}>
                    {t}
                  </span>
                ))}
            </div>
            <div className="card-actions">
              <Link to={`/presets/${p.id}`} className="btn secondary">
                Read tutorial
              </Link>
              <button className="btn" disabled={busy !== null} onClick={() => clone(p.id)}>
                {busy === p.id ? "Cloning…" : "Use this strategy"}
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
