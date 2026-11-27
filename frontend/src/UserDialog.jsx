// A native modal owns focus containment and Escape. Fields stay mounted on failed writes.
import React, { useLayoutEffect, useRef, useState } from "react";
import { Icon, StateSelect } from "./controls.jsx";

export function UserDialog({ mode, user, api, onClose, onSaved, onSignIn }) {
  const dialog = useRef(null);
  const initialFocus = useRef(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const deleting = mode === "delete";
  const editing = mode === "edit";
  const action = deleting
    ? "Delete user"
    : editing
      ? "Save changes"
      : "Create user";

  useLayoutEffect(() => {
    const element = dialog.current;
    element.showModal();
    initialFocus.current.focus();
    return () => element.close();
  }, []);

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      if (deleting) await api.remove(user.id);
      else {
        const payload = {
          name: fields.get("name").trim(),
          age: Number(fields.get("age")),
          birth_state: fields.get("birth_state"),
        };
        if (editing) await api.replace(user.id, payload);
        else await api.create(payload);
      }
      onSaved();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      aria-labelledby="dialog-title"
      aria-describedby="dialog-description"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <button
        type="button"
        className="close plain"
        aria-label="Close dialog"
        disabled={busy}
        onClick={onClose}
      >
        <Icon name="close" />
      </button>
      {deleting && (
        <span className="danger-icon">
          <Icon name="delete" />
        </span>
      )}
      <h2 id="dialog-title">
        {deleting ? "Delete user?" : editing ? "Edit user" : "Add user"}
      </h2>
      <p id="dialog-description">
        {deleting ? (
          <>
            Are you sure you want to delete {user.name}?<br />
            This action cannot be undone.
          </>
        ) : editing ? (
          "Update the selected user’s details."
        ) : (
          "Enter the details for a new user."
        )}
      </p>
      <form onSubmit={submit}>
        {!deleting && (
          <fieldset disabled={busy}>
            <label>
              Full name
              <input
                name="name"
                ref={initialFocus}
                defaultValue={user?.name}
                required
                maxLength={120}
                pattern={".*\\S.*"}
                title="Enter a name with at least one non-space character."
                placeholder="Enter full name"
              />
            </label>
            <label>
              Age
              <input
                name="age"
                type="number"
                required
                min="0"
                max="130"
                step="1"
                defaultValue={user?.age}
                placeholder="Enter age"
              />
            </label>
            <div className="select-field">
              <label htmlFor="record-state">Birth state</label>
              <StateSelect
                id="record-state"
                name="birth_state"
                required
                defaultValue={user?.birth_state ?? ""}
                placeholder="Select birth state"
              />
            </div>
          </fieldset>
        )}
        {error && (
          <div role="alert">
            {error.message}
            {error.status === 401 && (
              <button className="plain" type="button" onClick={onSignIn}>
                Sign in again
              </button>
            )}
          </div>
        )}
        <footer className="dialog-actions">
          <button
            type="button"
            ref={deleting ? initialFocus : undefined}
            disabled={busy}
            onClick={onClose}
          >
            Cancel
          </button>
          <button
            className={deleting ? "danger" : "primary"}
            disabled={busy || error?.status === 401}
          >
            {busy ? "Working…" : action}
          </button>
        </footer>
      </form>
    </dialog>
  );
}
