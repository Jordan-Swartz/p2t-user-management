// Shared form controls and the small outline icons shown in the exported frames.
import React from "react";
import { states } from "./states.js";

const paths = {
  add: "M12 4v16M4 12h16",
  edit: "m3 16-1 6 6-1L21 8l-5-5zM14 5l5 5",
  delete: "M3 6h18M8 6V3h8v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
  logout: "M9 3H4v18h5m6-15 6 6-6 6m-7-6h13",
  close: "m4 4 16 16M20 4 4 20",
  lock: "M6 10V7a6 6 0 0 1 12 0v3M3 10h18v12H3z",
  arrow: "M3 12h17m-7-7 7 7-7 7",
};
export function Icon({ name }) {
  return (
    <svg
      className="icon"
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={paths[name]} />
    </svg>
  );
}

export function StateSelect({ placeholder, ...props }) {
  return (
    <select {...props}>
      <option value="">{placeholder}</option>
      {Object.entries(states).map(([code, name]) => (
        <option key={code} value={code}>
          {name}
        </option>
      ))}
    </select>
  );
}
