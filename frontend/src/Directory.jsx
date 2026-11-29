// The directory owns the active filter and reloads that same query after a successful mutation.
// A superseded filter request cannot replace a newer result.
import React, { useEffect, useRef, useState } from "react";
import { Icon, StateSelect } from "./controls.jsx";
import { states } from "./states.js";
import { UserDialog } from "./UserDialog.jsx";

export function Directory({ api, permissions, onLogOut, onSignIn }) {
  const filterControl = useRef(null);
  const [filter, setFilter] = useState("");
  const [version, setVersion] = useState(0);
  const [result, setResult] = useState(null);
  const [dialog, setDialog] = useState(null);
  const [notice, setNotice] = useState("");
  const canWrite = permissions.has("write:users");
  const canDelete = permissions.has("delete:users");
  const hasActions = canWrite || canDelete;
  const current =
    result?.filter === filter && result.version === version ? result : null;

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const rows = await api.list(filter, controller.signal);
        if (!controller.signal.aborted) setResult({ filter, version, rows });
      } catch (error) {
        if (!controller.signal.aborted) setResult({ filter, version, error });
      }
    }
    load();
    return () => controller.abort();
  }, [api, filter, version]);

  // A refreshed list replaces its row buttons. Give keyboard users a stable
  // destination when a successful edit or delete removes the original opener.
  useEffect(() => {
    if (version > 0 && document.activeElement === document.body) {
      filterControl.current?.focus({ preventScroll: true });
    }
  }, [version]);

  function saved() {
    const messages = {
      add: "User created.",
      edit: "Changes saved.",
      delete: "User deleted.",
    };
    setNotice(messages[dialog.mode]);
    setDialog(null);
    setVersion((value) => value + 1);
  }

  return (
    <main className="dashboard glass">
      <header className="topbar">
        <div className="brand">
          <strong>P2T</strong> User Management
        </div>
        <div className="account">
          <span className="role">{hasActions ? "Admin" : "Viewer"}</span>
          <button className="plain" onClick={onLogOut}>
            <Icon name="logout" />
            Log out
          </button>
        </div>
      </header>
      <h1>Users</h1>
      <p>
        {hasActions ? "View and manage user records." : "View user records."}
      </p>
      <div className="toolbar">
        <StateSelect
          ref={filterControl}
          aria-label="Filter by birth state"
          placeholder="All birth states"
          value={filter}
          onChange={(e) => {
            setFilter(e.target.value);
            setNotice("");
          }}
        />
        {canWrite && (
          <button
            className="primary"
            onClick={() => setDialog({ mode: "add" })}
          >
            <Icon name="add" />
            Add user
          </button>
        )}
      </div>
      {current?.rows?.length > 0 ? (
        <div className="table-wrap">
          <table aria-label="Users">
            <thead>
              <tr>
                <th scope="col">Full name</th>
                <th scope="col">Age</th>
                <th scope="col">Birth state</th>
                {hasActions && <th scope="col">Actions</th>}
              </tr>
            </thead>
            <tbody>
              {current.rows.map((user) => (
                <tr key={user.id}>
                  <th scope="row">{user.name}</th>
                  <td data-label="Age">{user.age}</td>
                  <td data-label="Birth state">{states[user.birth_state]}</td>
                  {hasActions && (
                    <td className="actions">
                      <div>
                        {canWrite && (
                          <button
                            className="plain"
                            aria-label={`Edit ${user.name}`}
                            onClick={() => setDialog({ mode: "edit", user })}
                          >
                            <Icon name="edit" />
                            Edit
                          </button>
                        )}
                        {canDelete && (
                          <button
                            className="plain danger-text"
                            aria-label={`Delete ${user.name}`}
                            onClick={() => setDialog({ mode: "delete", user })}
                          >
                            <Icon name="delete" />
                            Delete
                          </button>
                        )}
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : current?.error ? (
        <div role="alert" className="panel">
          {current.error.message}
          {current.error.status === 401 ? (
            <button onClick={onSignIn}>Sign in again</button>
          ) : (
            <button onClick={() => setVersion((value) => value + 1)}>
              Refresh directory
            </button>
          )}
        </div>
      ) : (
        <div className="panel" role="status">
          {current
            ? filter
              ? `No users born in ${states[filter]}.`
              : "No users yet."
            : "Loading users…"}
        </div>
      )}
      <p className="summary" role="status">
        {notice && notice + " "}
        {current?.rows &&
          `Showing ${current.rows.length} ${current.rows.length === 1 ? "user" : "users"}${filter ? " born in " + states[filter] : ""}`}
      </p>
      {dialog && (
        <UserDialog
          {...dialog}
          api={api}
          onClose={() => setDialog(null)}
          onSaved={saved}
          onSignIn={onSignIn}
        />
      )}
    </main>
  );
}
