from beanie import PydanticObjectId

from app.models.vehicle import Vehicle


class VehicleRepository:
    @staticmethod
    async def get(vid) -> Vehicle | None:
        try:
            return await Vehicle.get(PydanticObjectId(str(vid)))
        except Exception:
            return None

    @staticmethod
    async def by_owner(owner_id) -> list[Vehicle]:
        return await Vehicle.find({"owner_id": owner_id}).sort("created_at").to_list()

    @staticmethod
    async def by_plate(plate: str) -> Vehicle | None:
        return await Vehicle.find_one({"plate_number": plate})
