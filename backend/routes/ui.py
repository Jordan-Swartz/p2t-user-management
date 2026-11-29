"""Serve the browser build and its three public Auth0 settings on the API origin."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.settings import Settings

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def install_ui(app: FastAPI, settings: Settings) -> None:
    """Expose only the built assets. API-only development also works without a UI build."""

    @app.get("/ui-config.json", include_in_schema=False)
    def public_config() -> JSONResponse:
        if not settings.auth0_spa_client_id:
            raise HTTPException(status_code=503, detail="Browser sign-in is not configured")
        return JSONResponse(
            {
                "domain": settings.auth0_domain,
                "audience": settings.auth0_audience,
                "clientId": settings.auth0_spa_client_id,
            },
            headers={"Cache-Control": "no-store"},
        )

    if (DIST / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="ui-assets")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            # OAuth callbacks also return here. Keep callback URLs out of referrers.
            return FileResponse(
                DIST / "index.html",
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )

        @app.get("/inter-license.txt", include_in_schema=False)
        def font_license() -> FileResponse:
            return FileResponse(DIST / "inter-license.txt")
