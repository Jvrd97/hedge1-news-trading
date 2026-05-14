import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState, useCallback } from "react";

import { AccountPage } from "@/pages/AccountPage";
import { HealthPage } from "@/pages/HealthPage";
import { NewsPage } from "@/pages/NewsPage";
import { SignalsPage } from "@/pages/SignalsPage";

import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

type Route = "health" | "news" | "signals" | "account";

function getRoute(): Route {
  if (window.location.hash === "#/news") return "news";
  if (window.location.hash === "#/signals") return "signals";
  if (window.location.hash === "#/account") return "account";
  return "health";
}

function Nav({ current }: { current: Route }) {
  const linkClass = (route: Route) =>
    [
      "px-3 py-1 rounded text-sm font-medium transition-colors",
      current === route
        ? "bg-accent text-accent-foreground"
        : "text-muted-foreground hover:text-foreground",
    ].join(" ");

  return (
    <nav className="fixed top-0 left-0 right-0 z-10 flex gap-2 px-6 py-3 bg-background/80 backdrop-blur border-b border-border">
      <a href="#/" className={linkClass("health")}>Health</a>
      <a href="#/news" className={linkClass("news")}>News</a>
      <a href="#/signals" className={linkClass("signals")}>Signals</a>
      <a href="#/account" className={linkClass("account")}>Account</a>
    </nav>
  );
}

export function App() {
  const [route, setRoute] = useState<Route>(getRoute);

  const handleHashChange = useCallback(() => setRoute(getRoute()), []);

  useEffect(() => {
    document.documentElement.classList.add("dark");
    window.addEventListener("hashchange", handleHashChange);
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, [handleHashChange]);

  return (
    <QueryClientProvider client={queryClient}>
      <Nav current={route} />
      <div className="pt-12">
        {route === "news" ? (
          <NewsPage />
        ) : route === "signals" ? (
          <SignalsPage />
        ) : route === "account" ? (
          <AccountPage />
        ) : (
          <HealthPage />
        )}
      </div>
    </QueryClientProvider>
  );
}

export default App;
