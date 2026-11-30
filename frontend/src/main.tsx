import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, HashRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./index.css";
import "./studio.css";
import App from "./App";
import { AdminSession } from "./components/admin-session";

const consoleApp = <AdminSession><App /></AdminSession>;

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      staleTime: 30_000,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      {import.meta.env.BASE_URL === "/admin/"
        ? <HashRouter>{consoleApp}</HashRouter>
        : <BrowserRouter>{consoleApp}</BrowserRouter>}
    </QueryClientProvider>
  </StrictMode>,
);
