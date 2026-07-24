from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.contract import Milestone
from app.schemas.contract import MilestoneAchieve, MilestoneResponse
from app.services.contract_service import achieve_milestone

router = APIRouter(prefix="/api/milestones", tags=["milestones"])


@router.get("/{milestone_id}", response_model=MilestoneResponse)
def get_milestone_endpoint(milestone_id: int, db: Session = Depends(get_db)):
    ms = db.get(Milestone, milestone_id)
    if not ms:
        raise HTTPException(status_code=404, detail="Milestone not found")
    return ms


@router.post("/{milestone_id}/achieve", response_model=MilestoneResponse)
def achieve_milestone_endpoint(
    milestone_id: int, data: MilestoneAchieve, db: Session = Depends(get_db)
):
    try:
        ms = achieve_milestone(db, milestone_id, data.achieved_date)
        db.commit()
        return ms
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
