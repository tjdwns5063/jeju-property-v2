from datetime import date

from fastapi import HTTPException


def validate_start_date(start_date: date | None, as_of: date | None) -> None:
    if start_date is not None and (as_of is None or start_date > as_of):
        raise HTTPException(status_code=422, detail="start_date requires an as_of on or after it")
