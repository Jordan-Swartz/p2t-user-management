# React interface

From the repository root run `docker compose up --build`, open [the directory](http://127.0.0.1:8000) and choose **Sign in** to use the configured reviewer tenant.

Run these commands from this directory using Node 22.12 or newer.

```sh
npm ci
npm run format:check
npm test
npm run build
npx playwright install chromium
npm run test:browser
```

To run the browser checks with an installed copy of Google Chrome, use `PLAYWRIGHT_CHANNEL=chrome npm run test:browser`. Playwright starts a loopback Vite server on port 4195. The interaction tests use synthetic records and intercept HTTP in the browser. The sign-in test checks the actual SDK redirect against a synthetic authorization endpoint.

The production entry point reads the public `domain`, `clientId`, and `audience` strings from the same origin at `/ui-config.json`. The Auth0 React SDK starts Universal Login with PKCE and keeps tokens in memory. The configured callback and logout URL must match the browser origin. User requests go to `/api/users` with a bearer token. The verified backend permissions determine which operations succeed.

Vite writes the static site to `dist/`. The standalone dev server needs the runtime settings and API on its origin for live use. If public configuration is unavailable, the sign-in screen offers a retry.
