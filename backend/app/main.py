from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings

settings = get_settings()


def create_app() -> FastAPI:
    app = FastAPI(
        title="StorySeed API",
        version="0.1.0",
    )

    # CORS 설정
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health_check() -> dict:
        return {
            "status": "ok",
            "service": "storyseed-api",
            "env": settings.app_env,
        }

    @app.get("/")
    async def root() -> dict:
        return {
            "service": "StorySeed API",
            "version": "0.1.0",
            "docs": "/docs",
        }

    from app.api import auth, children, projects, artworks, voice_notes, jobs, ws, bible, series, privacy, books, outline, media, pages
    app.include_router(auth.router)
    app.include_router(privacy.router)
    app.include_router(children.router)
    app.include_router(bible.router)
    app.include_router(bible.characters_router)
    app.include_router(series.router)
    app.include_router(projects.router)
    app.include_router(projects.project_router)
    app.include_router(artworks.router)
    app.include_router(voice_notes.router)
    app.include_router(jobs.router)
    app.include_router(outline.router)
    app.include_router(pages.router)
    app.include_router(books.router)
    app.include_router(books.gift_router)
    app.include_router(media.router)
    app.include_router(ws.router)

    return app


app = create_app()
