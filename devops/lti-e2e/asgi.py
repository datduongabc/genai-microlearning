# The API under /api, as Caddy and CloudFront serve it, so the redirect URI matches.
from pathlib import Path

from app.main import app as api
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles


class Frontend(StaticFiles):
    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or Path(path).suffix:
                raise
            # React Router handles the launch and learner routes after a direct navigation.
            return await super().get_response("index.html", scope)


dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
routes = [Mount("/api", app=api)]
if (dist / "index.html").is_file():
    routes.append(Mount("/", app=Frontend(directory=dist, html=True)))
app = Starlette(routes=routes)
