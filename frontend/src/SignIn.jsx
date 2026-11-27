// Shared landing screen for signed-out, loading, and recoverable access states.
import React from "react";
import wordmark from "./assets/p2t.png";
import { Icon } from "./controls.jsx";

export function SignIn({
  message = "Sign in to access your dashboard",
  action = "Sign in",
  onAction,
  error = false,
}) {
  return (
    <main className="landing glass">
      <img className="monogram" src={wordmark} alt="P2T" />
      <h1>User Management</h1>
      <p role={error ? "alert" : "status"}>{message}</p>
      {onAction && (
        <button className="primary" onClick={onAction}>
          {action}
          <Icon name="arrow" />
        </button>
      )}
      <small>
        <Icon name="lock" />
        Secured by Auth0
      </small>
    </main>
  );
}
