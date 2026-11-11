from typing import Dict, Literal
from pydantic import BaseModel, Field


class TariffsSchema(BaseModel):
    currency: str
    unlock_fee: float
    rates_per_minute: Dict[str, float]


class QuoteSchema(BaseModel):
    bike_id: str
    bike_model: str
    bike_status: str
    tariff: Literal["standard", "ebike"]
    duration_minutes: int
    unlock_fee: float
    rate_per_minute: float
    estimated_cost: float
    currency: str


class ChargeRequestSchema(BaseModel):
    user_id: str = Field(..., min_length=3, max_length=32, description="Identyfikator użytkownika, np. usr_99")
    bike_id: str = Field(..., min_length=3, max_length=10, description="Identyfikator roweru, np. BIKE-01")
    duration_minutes: int = Field(..., ge=1, le=1440, description="Czas przejazdu w minutach")


class ChargeResponseSchema(BaseModel):
    transaction_id: str
    user_id: str
    bike_id: str
    bike_model: str
    duration_minutes: int
    tariff: Literal["standard", "ebike"]
    amount: float
    currency: str
    status: Literal["completed"]
