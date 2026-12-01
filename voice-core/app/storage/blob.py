import os
import shutil
from pathlib import Path
from typing import Optional
from app.config import settings


def init_storage():
    os.makedirs(settings.LOCAL_STORAGE_DIR, exist_ok=True)


def save_audio_file(file_id: str, content: bytes, extension: str = "wav") -> str:
    init_storage()
    filename = f"{file_id}.{extension}"
    file_path = os.path.join(settings.LOCAL_STORAGE_DIR, filename)
    with open(file_path, "wb") as f:
        f.write(content)
    return file_path


def read_audio_file(file_path: str) -> Optional[bytes]:
    if not os.path.exists(file_path):
        return None
    with open(file_path, "rb") as f:
        return f.read()


def delete_audio_file(file_path: str) -> bool:
    if os.path.exists(file_path):
        try:
            os.remove(file_path)
            return True
        except Exception:
            return False
    return False

