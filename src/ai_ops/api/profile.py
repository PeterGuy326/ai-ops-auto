"""Owner-only workbench readout of the three profile libraries."""

from fastapi import APIRouter, Depends, Response

from ..personal_im.store import Store
from ..profile.publish import overview
from .personal_im import personal_admin, personal_store

router = APIRouter(tags=["personal-profile"])


@router.get("/profile")
def profile(
    response: Response,
    _: str = Depends(personal_admin("im:read")),
    store: Store = Depends(personal_store),
):
    response.headers["Cache-Control"] = "no-store"
    return overview(store)
