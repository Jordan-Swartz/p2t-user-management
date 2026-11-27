// Imported by Playwright's intercepted HTML only. No test entry is in the production bundle.
import React from "react";
import { createRoot } from "react-dom/client";
import { Directory } from "../src/Directory.jsx";
import { SignIn } from "../src/SignIn.jsx";
import { createUsersApi } from "../src/users-api.js";
import "../src/styles.css";

export function renderFixture(permissions) {
  const root = createRoot(document.getElementById("root"));
  const signIn = () => root.render(<SignIn onAction={() => {}} />);
  if (!permissions) return signIn();
  root.render(
    <Directory
      permissions={new Set(permissions)}
      api={createUsersApi(() => "fixture")}
      onLogOut={signIn}
      onSignIn={signIn}
    />,
  );
}
