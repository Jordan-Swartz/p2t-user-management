// Load the same-origin public SPA settings before initializing the SDK.
// Until the server supplies configuration the app presents a retry screen.
import React from "react";
import { createRoot } from "react-dom/client";
import { Auth0Provider } from "@auth0/auth0-react";
import { App } from "./App.jsx";
import { SignIn } from "./SignIn.jsx";
import "./styles.css";

const root = createRoot(document.getElementById("root"));
async function start() {
  root.render(<SignIn message="Loading sign-in…" />);
  try {
    const response = await fetch("/ui-config.json", {
      cache: "no-store",
      mode: "same-origin",
      redirect: "error",
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error();
    const { domain, clientId, audience } = await response.json();
    if (
      typeof domain !== "string" ||
      !/^[a-z0-9.-]+\.[a-z]{2,}$/i.test(domain) ||
      typeof clientId !== "string" ||
      !clientId.trim() ||
      typeof audience !== "string" ||
      !audience.trim()
    ) {
      throw new Error();
    }
    root.render(
      <Auth0Provider
        domain={domain}
        clientId={clientId}
        cacheLocation="memory"
        useRefreshTokens={false}
        authorizationParams={{
          audience,
          redirect_uri: window.location.origin,
          scope: "openid profile read:users write:users delete:users",
        }}
        onRedirectCallback={() =>
          window.history.replaceState({}, document.title, "/")
        }
      >
        <App />
      </Auth0Provider>,
    );
  } catch {
    root.render(
      <SignIn
        error
        message="Sign-in configuration is unavailable."
        action="Try again"
        onAction={start}
      />,
    );
  }
}
start();
