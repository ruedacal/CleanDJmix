"""Routers FastAPI del backend local. Montaje único vía ``include_all``."""

from fastapi import FastAPI


def include_all(app: FastAPI) -> None:
    from routers.spotify_router import router as spotify_router
    from routers.superflac_router import router as superflac_router
    from routers.itunes_router import router as itunes_router

    app.include_router(spotify_router)
    app.include_router(superflac_router)
    app.include_router(itunes_router)
