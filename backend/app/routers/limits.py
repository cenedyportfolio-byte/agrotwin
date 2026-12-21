"""How much of the computer's RAM and GPU memory AgroTwin may use (admins:
the Settings page). Saved values apply to the work from then on; a detailed
map that is running keeps the RAM it started with."""

from fastapi import APIRouter, Depends

from app import auth, schemas
from app.services import limits

router = APIRouter(prefix="/api/limits", tags=["limits"], dependencies=[Depends(auth.require_admin)])


@router.get("", response_model=schemas.LimitsOut)
def get_limits():
    """The limits, and this computer's RAM and GPU with what is in use now."""
    return limits.status()


@router.put("", response_model=schemas.LimitsOut)
def set_limits(payload: schemas.LimitsIn):
    limits.save(payload.ram_percent, payload.gpu_percent)
    return limits.status()
