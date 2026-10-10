from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse

from app.api.deps import current_user
from app.models import User

router = APIRouter(prefix="/api/media")


@router.get("/{media_id}")
def get_media(
    media_id: str,
    request: Request,
    user: User = Depends(current_user),
) -> FileResponse:
    # Вложения — это то, что игрок прислал в обращение: скриншоты, а иногда и
    # фотографии документов. Судье они не положены: его доступ — признак
    # «проверен» и ничего больше. Остальные роли пускаем как раньше: у КМ это
    # переписка, у менеджера инвайтов — картинки рассылок.
    if user.role == "judge":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="judge role has no access to attachments")
    store = getattr(request.app.state, "media", None)
    path = store.find(media_id) if store is not None else None
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="media not found")
    return FileResponse(path)
