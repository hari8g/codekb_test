import { useEffect, useState, useRef } from "react";
import { BrowserRouter, Routes, Route, useNavigate, useLocation } from "react-router-dom";
import BoschHeader from "./components/BoschHeader";
import AppLayout from "@cloudscape-design/components/app-layout";
import SideNavigation from "@cloudscape-design/components/side-navigation";
import SpaceList from "./pages/SpaceList";
import CreateSpace from "./pages/CreateSpace";
import SpaceDetail from "./pages/SpaceDetail";
import Overview from "./pages/Overview";
import Settings from "./pages/Settings";
import GitCredentials from "./pages/GitCredentials";
import GlobalSearch from "./pages/GlobalSearch";
import AgentChat from "./pages/AgentChat";
import Hyperspaces from "./pages/Hyperspaces";
import HyperspaceDetail from "./pages/HyperspaceDetail";
import CreateHyperspace from "./pages/CreateHyperspace";
import Documentation from "./pages/Documentation";
import Calibrated from "./pages/Calibrated";
import Build from "./pages/Build";
import {
  isAuthEnabled,
  isAuthenticated,
  getUser,
  login,
  logout,
  handleCallback,
} from "./auth";

/** Handles the /auth/callback route — exchanges code for tokens then redirects to /. */
function AuthCallback() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const handled = useRef(false);

  useEffect(() => {
    if (handled.current) return;
    handled.current = true;

    const params = new URLSearchParams(window.location.search);
    const errorDesc = params.get("error_description") || params.get("error");
    if (errorDesc) {
      console.error("Auth callback error:", errorDesc);
      setError(errorDesc);
      sessionStorage.setItem("auth_error", "true");
      return;
    }

    handleCallback()
      .then((success) => {
        if (success) {
          sessionStorage.removeItem("auth_error");
          navigate("/", { replace: true });
        } else {
          setError("Failed to exchange authorization code for tokens.");
          sessionStorage.setItem("auth_error", "true");
        }
      })
      .catch((e) => {
        console.error("Auth callback exchange threw:", e);
        setError(`Sign-in error: ${e instanceof Error ? e.message : String(e)}`);
        sessionStorage.setItem("auth_error", "true");
      });
  }, [navigate]);

  if (error) {
    return (
      <div style={{ padding: 40 }}>
        <h2>Sign-in failed</h2>
        <p style={{ color: "#d13212" }}>{error}</p>
        <p style={{ marginTop: 16 }}>
          <button onClick={() => { sessionStorage.removeItem("auth_error"); login(); }}>
            Try again
          </button>
        </p>
      </div>
    );
  }

  return <div style={{ padding: 40 }}>Signing in…</div>;
}

/**
 * Auth gate — renders children only if authenticated (or auth is disabled).
 * If not authenticated and no prior error, redirects to login ONCE.
 * If there was an auth error, shows the error instead of looping.
 */
function AuthGate({ children }: { children: React.ReactNode }) {
  const loginAttempted = useRef(false);

  // Auth not configured — render app normally
  if (!isAuthEnabled()) return <>{children}</>;

  // Already authenticated — render app
  if (isAuthenticated()) return <>{children}</>;

  // On the callback route — let AuthCallback handle it.
  if (window.location.pathname.replace(/\/+$/, "").endsWith("/auth/callback")) return <>{children}</>;

  // There was a previous auth error — show it, don't loop
  const authError = sessionStorage.getItem("auth_error");
  if (authError) {
    return (
      <div style={{ padding: 40 }}>
        <h2>Authentication required</h2>
        <p>A previous sign-in attempt failed. Check the browser console for details.</p>
        <p style={{ marginTop: 16 }}>
          <button onClick={() => { sessionStorage.removeItem("auth_error"); login(); }}>
            Sign in
          </button>
        </p>
      </div>
    );
  }

  // First attempt — redirect to login (only once)
  if (!loginAttempted.current) {
    loginAttempted.current = true;
    login();
  }

  return <div style={{ padding: 40 }}>Redirecting to sign in…</div>;
}

function navHref(path: string): string {
  if (path.startsWith("/spaces") || path === "/create") return "/spaces";
  if (path.startsWith("/hyperspaces")) return "/hyperspaces";
  if (path.startsWith("/search")) return "/search";
  if (path.startsWith("/agent")) return "/agent";
  if (path.startsWith("/build")) return "/build";
  if (path.startsWith("/git-creds")) return "/git-creds";
  if (path.startsWith("/settings")) return "/settings";
  if (path.startsWith("/calibrated")) return "/calibrated";
  if (path.startsWith("/docs")) return "/docs";
  return "/";
}

function Shell() {
  const navigate = useNavigate();
  const location = useLocation();
  const [user, setUser] = useState(getUser());

  useEffect(() => {
    setUser(getUser());
  }, [location]);

  return (
    <>
      <BoschHeader
        product="RIAF_v2"
        context="Understand your code, then change it"
        user={isAuthEnabled() && user ? user.email || "Signed in" : undefined}
        onHome={() => navigate("/")}
      />
      <AppLayout
        headerSelector="#app-header"
        toolsHide
        navigation={
          <SideNavigation
            header={{ text: "RIAF_v2", href: "/" }}
            activeHref={navHref(location.pathname)}
            onFollow={(e) => {
              e.preventDefault();
              navigate(e.detail.href);
            }}
            items={[
              { type: "link", text: "Home", href: "/" },
              {
                type: "section",
                text: "Your code",
                items: [
                  { type: "link", text: "Repositories", href: "/spaces" },
                  { type: "link", text: "Groups", href: "/hyperspaces" },
                  { type: "link", text: "Search", href: "/search" },
                ],
              },
              {
                type: "section",
                text: "Do something",
                items: [
                  { type: "link", text: "Dev agent", href: "/agent" },
                  { type: "link", text: "Build a change", href: "/build" },
                ],
              },
              {
                type: "section",
                text: "Setup",
                items: [
                  { type: "link", text: "Git access", href: "/git-creds" },
                  { type: "link", text: "Settings", href: "/settings" },
                  { type: "link", text: "Decision checks", href: "/calibrated" },
                  { type: "link", text: "Guide", href: "/docs" },
                ],
              },
            ]}
          />
        }
        content={
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/spaces" element={<SpaceList />} />
            <Route path="/create" element={<CreateSpace />} />
            <Route path="/search" element={<GlobalSearch />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/git-creds" element={<GitCredentials />} />
            <Route path="/spaces/:spaceId" element={<SpaceDetail />} />
            <Route path="/agent" element={<AgentChat />} />
            <Route path="/hyperspaces" element={<Hyperspaces />} />
            <Route path="/hyperspaces/new" element={<CreateHyperspace />} />
            <Route path="/hyperspaces/:hyperspaceId" element={<HyperspaceDetail />} />
            <Route path="/docs" element={<Documentation />} />
            <Route path="/calibrated" element={<Calibrated />} />
            <Route path="/build" element={<Build />} />
            <Route path="/auth/callback" element={<AuthCallback />} />
          </Routes>
        }
      />
    </>
  );
}

export default function App() {
  const basename = import.meta.env.BASE_URL.replace(/\/+$/, '') || '/';
  return (
    <BrowserRouter basename={basename}>
      <AuthGate>
        <Shell />
      </AuthGate>
    </BrowserRouter>
  );
}
