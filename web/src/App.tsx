// App shell: navigation, routes and the global disclaimer footer.
import { NavLink, Route, Routes } from "react-router-dom";
import Builder from "./pages/Builder";
import History from "./pages/History";
import Optimization from "./pages/Optimization";
import OptimizeSetup from "./pages/OptimizeSetup";
import PresetDetail from "./pages/PresetDetail";
import Presets from "./pages/Presets";
import Report from "./pages/Report";
import Strategies from "./pages/Strategies";

export default function App() {
  return (
    <div className="app">
      <header className="topbar">
        <NavLink to="/" className="brand">
          Stratify <span className="badge">test build</span>
        </NavLink>
        <nav>
          <NavLink to="/" end>
            Starter strategies
          </NavLink>
          <NavLink to="/strategies">My strategies</NavLink>
          <NavLink to="/runs">History</NavLink>
        </nav>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Presets />} />
          <Route path="/presets/:id" element={<PresetDetail />} />
          <Route path="/strategies" element={<Strategies />} />
          <Route path="/strategies/:id" element={<Builder />} />
          <Route path="/strategies/:id/optimize" element={<OptimizeSetup />} />
          <Route path="/optimizations/:id" element={<Optimization />} />
          <Route path="/runs" element={<History />} />
          <Route path="/runs/:id" element={<Report />} />
        </Routes>
      </main>
      <footer className="footer">
        Research tool only. Backtested results are hypothetical and are not financial advice. Market data: Yahoo
        Finance (personal use only).
      </footer>
    </div>
  );
}
