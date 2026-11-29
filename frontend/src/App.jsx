// Auth0 owns the PKCE redirect and in-memory access tokens. Only display permissions enter React state.
import React, { useEffect, useMemo, useState } from "react";
import { useAuth0 } from "@auth0/auth0-react";
import { Directory } from "./Directory.jsx";
import { SignIn } from "./SignIn.jsx";
import { createUsersApi, permissionsForDisplay } from "./users-api.js";

export function App() {
  const {
    isLoading,
    isAuthenticated,
    error,
    user,
    getAccessTokenSilently,
    loginWithRedirect,
    logout,
  } = useAuth0();
  const [access, setAccess] = useState(null);
  const [failedAction, setFailedAction] = useState(null);
  const api = useMemo(
    () => createUsersApi(getAccessTokenSilently),
    [getAccessTokenSilently],
  );
  const subject = user?.sub;
  useEffect(() => {
    let active = true;
    if (isAuthenticated && subject) {
      getAccessTokenSilently()
        .then((token) => {
          if (active)
            setAccess({ subject, permissions: permissionsForDisplay(token) });
        })
        .catch(() => {
          if (active) setAccess({ subject, expired: true });
        });
    } else setAccess(null);
    return () => {
      active = false;
    };
  }, [subject, isAuthenticated, getAccessTokenSilently]);

  useEffect(() => {
    // The SDK cleans up successful callbacks via onRedirectCallback. It reports
    // canceled or failed callbacks through error before that hook runs.
    const params = new URLSearchParams(window.location.search);
    if (
      error &&
      params.has("state") &&
      (params.has("code") || params.has("error"))
    ) {
      window.history.replaceState({}, document.title, "/");
    }
  }, [error]);

  const signIn = () =>
    loginWithRedirect().catch(() => setFailedAction("login"));
  const logOut = () =>
    logout({ logoutParams: { returnTo: window.location.origin } }).catch(() =>
      setFailedAction("logout"),
    );
  if (error || failedAction) {
    const loggingOut = failedAction === "logout";
    return (
      <SignIn
        error
        message={
          loggingOut
            ? "Could not sign out. Try again."
            : "Could not complete sign-in. Try again."
        }
        action={loggingOut ? "Try signing out again" : "Sign in again"}
        onAction={loggingOut ? logOut : signIn}
      />
    );
  }
  if (isLoading) return <SignIn message="Checking your session…" />;
  if (!isAuthenticated) return <SignIn onAction={signIn} />;
  if (!access || access.subject !== subject)
    return <SignIn message="Checking access…" />;
  if (access.expired)
    return (
      <SignIn
        error
        message="Your session has expired."
        action="Sign in again"
        onAction={signIn}
      />
    );
  if (!access.permissions.has("read:users"))
    return (
      <SignIn
        error
        message="This account cannot view user records."
        action="Log out"
        onAction={logOut}
      />
    );
  return (
    <Directory
      key={subject}
      api={api}
      permissions={access.permissions}
      onLogOut={logOut}
      onSignIn={signIn}
    />
  );
}
