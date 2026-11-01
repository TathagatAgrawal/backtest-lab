// "My strategies": list, open, delete, and create a blank strategy.
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type Strategy, type StrategySpec } from "../api";
import { ErrorBox, fmtDate } from "../util";

const BLANK: StrategySpec = {
  metadata: { name: "New strategy" },
  parameters: {},
  indicators: [{ id: "sma", fn: "SMA", inputs: { source: "close" }, params: { length: 50 } }],
  rules: {
    long_entry: { id: "e1", op: "crosses_above", left: { price: "close" }, right: { ind: "sma" } },
    long_exit: { id: "x1", op: "crosses_below", left: { price: "close" }, right: { ind: "sma" } },
  },
  risk: { allow_short: false },
  sizing: { method: "percent_equity", value: 0.95 },
};

export default function Strategies() {
  const [items, setItems] = useState<Strategy[]>([]);
  const [error, setError] = useState<unknown>(null);
  const navigate = useNavigate();

  const load = () => api.strategies().then(setItems).catch(setError);
  useEffect(() => {
    load();
  }, []);

  const create = async () => {
    try {
      const s = await api.createStrategy({ spec: BLANK });
      navigate(`/strategies/${s.id}`);
    } catch (e) {
      setError(e);
    }
  };

  const remove = async (s: Strategy) => {
    if (!confirm(`Delete "${s.name}" and all its versions? Its runs stay in History.`)) return;
    await api.deleteStrategy(s.id).catch(setError);
    load();
  };

  return (
    <div className="page">
      <div className="row-between">
        <h1>My strategies</h1>
        <button className="btn" onClick={create}>
          + New blank strategy
        </button>
      </div>
      <ErrorBox error={error} />
      {items.length === 0 ? (
        <p className="muted">
          No strategies yet. Start from a <Link to="/">starter strategy</Link> or create a blank one.
        </p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Version</th>
              <th>From preset</th>
              <th>Runs</th>
              <th>Updated</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {items.map((s) => (
              <tr key={s.id}>
                <td>
                  <Link to={`/strategies/${s.id}`}>{s.name}</Link>
                </td>
                <td>v{s.latest_version}</td>
                <td>{s.preset_id ?? "—"}</td>
                <td>{s.runs ?? 0}</td>
                <td>{fmtDate(s.updated_at)}</td>
                <td className="right">
                  <button className="btn small danger" onClick={() => remove(s)}>
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
