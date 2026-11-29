// Playwright supplies synthetic SDK state here. All directory requests are intercepted.
import React from "react";
import { createRoot } from "react-dom/client";
import { Auth0Context } from "@auth0/auth0-react";
import { App } from "../src/App.jsx";
import "../src/styles.css";

export function renderFixture(permissions) {
  const root = createRoot(document.getElementById("root"));
  const marker =
    "fixture." + btoa(JSON.stringify({ permissions })) + ".fixture";
  const render = (authenticated) =>
    root.render(
      <Auth0Context.Provider
        value={{
          isLoading: false,
          isAuthenticated: authenticated,
          user: authenticated ? { sub: "fixture-user" } : undefined,
          getAccessTokenSilently: async () => marker,
          loginWithRedirect: async () => {},
          logout: async ({ logoutParams }) => {
            if (logoutParams.returnTo !== window.location.origin)
              throw new Error("Unexpected logout origin");
            render(false);
          },
        }}
      >
        <App />
      </Auth0Context.Provider>,
    );
  render(Boolean(permissions));
}
