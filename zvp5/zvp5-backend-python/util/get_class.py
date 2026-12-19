from fastapi import HTTPException
from db import backends
from util.oid import validate_object_id


async def get_user_classname(user_id: str):
    validate_object_id(user_id)
    user = await backends.get_users_repo().get_by_oid(user_id)
    if not user:
        return HTTPException(status_code=404, detail="User not found")

    class_id = user.get("class_id")
    if not class_id:
        return HTTPException(status_code=404, detail="User not in any class")

    class_name = await backends.get_groups_repo().get(class_id)
    if not class_name:
        return HTTPException(status_code=404, detail="User not in any class")

    return class_name["name"]
