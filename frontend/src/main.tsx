import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Route, Routes } from "react-router-dom";
import "./index.css";
import Layout from "./components/Layout";
import Audit from "./pages/Audit";
import InvestigationDetail from "./pages/InvestigationDetail";
import HowItWorks from "./pages/HowItWorks";
import Investigations from "./pages/Investigations";
import Monitor from "./pages/Monitor";
import Overview from "./pages/Overview";
import Regulations from "./pages/Regulations";
import ShipmentJourney from "./pages/ShipmentJourney";
import Shipments from "./pages/Shipments";
import Tasks from "./pages/Tasks";
import TrapPack from "./pages/TrapPack";

// HashRouter: deep links work when FastAPI serves the static build, with no server-side route config.
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <HashRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Overview />} />
          <Route path="monitor" element={<Monitor />} />
          <Route path="investigations" element={<Investigations />} />
          <Route path="investigations/:id" element={<InvestigationDetail />} />
          <Route path="shipments" element={<Shipments />} />
          <Route path="shipments/:id" element={<ShipmentJourney />} />
          <Route path="tasks" element={<Tasks />} />
          <Route path="regulations" element={<Regulations />} />
          <Route path="audit" element={<Audit />} />
          <Route path="how-it-works" element={<HowItWorks />} />
          <Route path="trap-pack" element={<TrapPack />} />
          <Route path="*" element={<p className="text-sm text-slate-500">Page not found.</p>} />
        </Route>
      </Routes>
    </HashRouter>
  </StrictMode>,
);
