from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class BikeSchema(BaseModel):
    id: str = Field(
        ...,
        min_length=3,
        max_length=10,
        description="Unikalny identyfikator roweru, np. BIKE-01",
    )
    model: str = Field(
        ...,
        min_length=2,
        description="Model roweru, np. Veturilo Standard",
    )
    status: Literal["free", "rented", "service"] = Field(
        "free",
        description="Status: free, rented, service",
    )

    model_config = ConfigDict(from_attributes=True)


class UpdateStatusSchema(BaseModel):
    status: str = Field(..., description="Nowy status roweru: free, rented lub service")
