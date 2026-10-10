import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider } from "next-themes";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";

import App from "./App";
import { ApiError } from "@/lib/api";
import { AuthProvider } from "@/lib/auth";
import { registerServiceWorker } from "@/lib/notify";
import { TournamentProvider } from "@/lib/tournament";
import { Toaster } from "@/components/ui/sonner";
import "./index.css";

// A 401 from any query/mutation means the session expired — send the user to login.
function onUnauthorized(error: unknown) {
  if (error instanceof ApiError && error.status === 401 && window.location.pathname !== "/login") {
    window.location.assign("/login");
  }
}

// Без service worker уведомления не показываются на мобильных, а панель
// нельзя добавить на домашний экран. Регистрируем сразу, до отрисовки.
void registerServiceWorker();

const queryClient = new QueryClient({
  queryCache: new QueryCache({ onError: onUnauthorized }),
  mutationCache: new MutationCache({ onError: onUnauthorized }),
  defaultOptions: {
    queries: {
      refetchInterval: 8000,
      refetchIntervalInBackground: false, // pause polling on hidden tabs
      refetchOnWindowFocus: true,
      retry: false,
      // Keep previous data visible while refetching so lists don't flash.
      placeholderData: (prev: unknown) => prev,
    },
  },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AuthProvider>
            <TournamentProvider>
              <App />
              <Toaster position="top-right" richColors />
            </TournamentProvider>
          </AuthProvider>
        </BrowserRouter>
      </QueryClientProvider>
    </ThemeProvider>
  </React.StrictMode>,
);
