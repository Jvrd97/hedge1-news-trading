import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState, useCallback } from "react";

import { useLlmHealthQuery } from "@/api/llm";
import { Badge } from "@/components/ui/badge";
import { AccountPage } from "@/pages/AccountPage";
import { AiPage } from "@/pages/AiPage";
import { DockerLogsPage } from "@/pages/DockerLogsPage";
import { HealthPage } from "@/pages/HealthPage";
import { LogsPage } from "@/pages/LogsPage";
import { NewsPage } from "@/pages/NewsPage";
import { SignalsPage } from "@/pages/SignalsPage";
import { TickersPage } from "@/pages/TickersPage";
import { TradesPage } from "@/pages/TradesPage";

import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

type Route =
  | "health"
  | "news"
  | "signals"
  | "trades"
  | "tickers"
  | "ai"
  | "account"
  | "logs"
  | "docker";

function getRoute(): Route {
  if (window.location.hash === "#/news") return "news";
  if (window.location.hash === "#/signals") return "signals";
  if (window.location.hash === "#/trades") return "trades";
  if (window.location.hash === "#/tickers") return "tickers";
  if (window.location.hash === "#/ai") return "ai";
  if (window.location.hash === "#/account") return "account";
  if (window.location.hash === "#/logs") return "logs";
  if (window.location.hash === "#/docker") return "docker";
  return "health";
}

function LlmStatusBadges() {
  const { data, isLoading, isError } = useLlmHealthQuery();
  if (isLoading) return <Badge variant="secondary">llm…</Badge>;
  if (isError || !data) return <Badge variant="destructive">llm:off</Badge>;

  const ollamaVariant =
    data.ollama === "ok" ? "success" : data.ollama === "model_missing" ? "secondary" : "destructive";
  const openaiVariant = data.openai === "configured" ? "success" : "destructive";

  const ollamaLabel =
    data.ollama === "ok" && data.qwen_model
      ? `qwen:${data.qwen_model.split(":")[1] ?? "ok"}`
      : `qwen:${data.ollama}`;

  return (
    <>
      <Badge variant={ollamaVariant} title={data.qwen_model ?? "model not loaded"}>
        {ollamaLabel}
      </Badge>
      <Badge variant={openaiVariant}>gpt:{data.openai}</Badge>
    </>
  );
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
    <nav className="fixed top-0 left-0 right-0 z-10 flex items-center gap-2 px-6 py-3 bg-background/80 backdrop-blur border-b border-border">
      <a href="#/" className={linkClass("health")}>Health</a>
      <a href="#/news" className={linkClass("news")}>News</a>
      <a href="#/signals" className={linkClass("signals")}>Signals</a>
      <a href="#/trades" className={linkClass("trades")}>Trades</a>
      <a href="#/tickers" className={linkClass("tickers")}>Tickers</a>
      <a href="#/ai" className={linkClass("ai")}>AI</a>
      <a href="#/account" className={linkClass("account")}>Account</a>
      <a href="#/logs" className={linkClass("logs")}>Logs</a>
      <a href="#/docker" className={linkClass("docker")}>Docker</a>
      <div className="ml-auto flex items-center gap-2">
        <LlmStatusBadges />
      </div>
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
        ) : route === "trades" ? (
          <TradesPage />
        ) : route === "tickers" ? (
          <TickersPage />
        ) : route === "ai" ? (
          <AiPage />
        ) : route === "account" ? (
          <AccountPage />
        ) : route === "logs" ? (
          <LogsPage />
        ) : route === "docker" ? (
          <DockerLogsPage />
        ) : (
          <HealthPage />
        )}
      </div>
    </QueryClientProvider>
  );
}

export default App;
